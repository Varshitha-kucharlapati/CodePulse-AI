import json
from collections import defaultdict
from datetime import timedelta
from pathlib import PurePosixPath

from sqlalchemy import or_, select

from backend.analysis.dependencies import analyze
from backend.analysis.git import AnalysisError, Git
from backend.analysis.service import repository_path
from backend.database.models import (
    CIBuild,
    Commit,
    SoftwareFailure,
    SourceFile,
    TestCase,
    TestExecution,
)
from backend.features import build_features
from backend.features.schema import iso
from backend.prediction.explanations import local
from backend.prediction.routes import outcome_history
from backend.prediction.runtime import eligible
from backend.regression.routes import classname_prefixes
from backend.release.engine import classify, diagnose, recommended_actions

BUILD_LIMIT = 100
TEST_LIMIT = 5000


def structure(organization, repository, base, head):
    if base is None:
        return None, "previous_release_base_not_supplied"
    try:
        path = repository_path(organization, repository)
        result = analyze(path, base, head)
        change_paths = {
            name.encode("utf-8", "replace").decode("utf-8")
            for change in Git(path).changes(base, head)
            for name in change[:2]
        }
    except AnalysisError as error:
        return None, str(error)
    changed, affected = {}, {}
    test_map = defaultdict(set)
    affected_tests = {}
    imports = {}
    for side in ("base", "head"):
        revision = result[side]
        nodes = {node["id"]: node for node in revision["nodes"]}
        for row in revision["affected"]:
            key = row["module"]
            if key not in affected or row["distance"] < affected[key]["distance"]:
                affected[key] = row
            if row["distance"] == 0:
                prior = changed.get(key, {})
                changed[key] = row | {
                    "path": nodes[key]["path"],
                    "criticality": max(row["criticality"], prior.get("criticality", 0)),
                }
        for module, names in revision["tests_by_module"].items():
            test_map[module].update(names)
        affected_tests.update(
            {
                node["path"]: node["id"]
                for node in nodes.values()
                if node["kind"] == "module" and node["test"]
            }
        )
        imports[side] = {
            (edge["source"], edge["target"])
            for edge in revision["edges"]
            if edge["relation"] == "imports"
            and nodes[edge["source"]]["module"] in revision["changed"]
        }
    dependency_files = sorted(
        path
        for path in change_paths
        if (
            PurePosixPath(path).name
            in {
                "pyproject.toml",
                "poetry.lock",
                "uv.lock",
                "Pipfile",
                "Pipfile.lock",
                "package.json",
                "package-lock.json",
            }
            or PurePosixPath(path).name.startswith("requirements")
        )
    )
    return {
        "dependency_files_changed": dependency_files,
        "changed_file_count": len(change_paths),
        "changed": sorted(changed.values(), key=lambda row: (-row["criticality"], row["module"])),
        "affected_module_count": sum(row["distance"] > 0 for row in affected.values()),
        "affected": sorted(affected.values(), key=lambda row: (row["distance"], row["module"])),
        "tests_by_module": {m: sorted(tests) for m, tests in test_map.items()},
        "test_modules_by_path": affected_tests,
        "dependency_changes": {
            "added": sorted(imports["head"] - imports["base"]),
            "removed": sorted(imports["base"] - imports["head"]),
        }
        if imports["head"] != imports["base"]
        else {},
        "partial": bool(result["base"]["gaps"] or result["head"]["gaps"]),
    }, None


def scope(table, organization, repository):
    return (table.organization_id == organization, table.repository_id == repository)


def release_prediction(session, model, organization, repository, sha, cutoff):
    if model is None:
        return {"status": "unavailable", "reason": "trained_model_not_loaded"}
    history = outcome_history(session, organization, repository, sha, cutoff)
    if history is None:
        return {"status": "unavailable", "reason": "history_limit_exceeded"}
    row = build_features(
        {
            "id": sha,
            "sha": sha,
            "repository": str(repository),
            "prediction_at": iso(cutoff),
            "history": history,
        }
    )["commit"]
    if not eligible(row):
        return {"status": "insufficient_data", "reason": "no_verified_prior_build_outcome"}
    prediction = model.predict(row)
    detail = local(model, row, prediction, history)
    return prediction | {
        "prediction_at": iso(cutoff),
        "history": detail["history"],
        "uncertainty": detail["uncertainty"],
    }


def test_module(case, path, structural):
    paths = structural["test_modules_by_path"] if structural else {}
    if path in paths:
        return paths[path]
    if case.framework == "junit" and case.external_key.startswith("["):
        try:
            classname, _ = json.loads(case.external_key)
            return next((m for m in classname_prefixes(classname) if m in paths.values()), None)
        except (TypeError, AttributeError, ValueError):
            pass
    return None


def observed(session, organization, repository, sha, cutoff, structural, logs):
    builds = session.scalars(
        select(CIBuild)
        .where(
            *scope(CIBuild, organization, repository),
            CIBuild.commit_sha == sha,
            CIBuild.status == "completed",
            CIBuild.updated_at < cutoff,
            CIBuild.conclusion.in_(("success", "failure")),
        )
        .order_by(CIBuild.updated_at.desc(), CIBuild.id)
        .limit(BUILD_LIMIT + 1)
    ).all()
    partial = len(builds) > BUILD_LIMIT
    failed_builds = {build.id for build in builds if build.conclusion == "failure"}
    builds = builds[:BUILD_LIMIT]
    ids = [build.id for build in builds]
    details = {
        build.id: {
            "build_id": build.id,
            "provider": build.provider,
            "run_id": build.external_run_id,
            "attempt": build.attempt,
            "conclusion": build.conclusion,
            "test_import_state": build.test_import_state,
            "observed_at": build.updated_at,
            "failed_tests": [],
            "error_inputs": [],
        }
        for build in builds
    }
    test_rows = session.execute(
        select(TestExecution, TestCase, SourceFile.path)
        .join(TestCase, TestCase.id == TestExecution.test_case_id)
        .outerjoin(SourceFile, SourceFile.id == TestCase.source_file_id)
        .where(
            *scope(TestExecution, organization, repository),
            TestExecution.build_id.in_(ids),
            TestExecution.updated_at < cutoff,
        )
        .order_by(TestExecution.outcome.in_(("failed", "error")).desc(), TestExecution.id)
        .limit(TEST_LIMIT + 1)
    ).all()
    partial |= len(test_rows) > TEST_LIMIT
    failed_test_ids = set()
    failed_tests = executed = 0
    for execution, case, path in test_rows[:TEST_LIMIT]:
        executed += execution.outcome != "skipped"
        if execution.outcome in {"failed", "error"}:
            failed_tests += 1
            failed_test_ids.add(case.id)
            details[execution.build_id]["failed_tests"].append(
                {
                    "id": str(execution.id),
                    "name": case.name,
                    "outcome": execution.outcome,
                    "module": test_module(case, path, structural),
                    "test_case_id": case.id,
                }
            )
    records = session.scalars(
        select(SoftwareFailure)
        .where(
            *scope(SoftwareFailure, organization, repository),
            SoftwareFailure.build_id.in_(ids),
            SoftwareFailure.occurred_at < cutoff,
            SoftwareFailure.updated_at < cutoff,
        )
        .order_by(SoftwareFailure.occurred_at.desc(), SoftwareFailure.id)
        .limit(101)
    ).all()
    fingerprints = set()
    for record in records[:100]:
        fingerprints.add(record.fingerprint)
        details[record.build_id]["error_inputs"].append((str(record.id), record.message[:32_000]))
    for log in logs:
        if log.build_id not in details or log.build_id not in failed_builds:
            raise ValueError("Log excerpts require a verified failed build for the current release")
        details[log.build_id]["error_inputs"].append((f"submitted:{log.build_id}", log.excerpt))
    summary = {
        "successes": sum(build.conclusion == "success" for build in builds),
        "failures": len(failed_builds & details.keys()),
        "executed_tests": executed,
        "failed_tests": failed_tests,
        "known_failure_in_build_window": bool(failed_builds),
        "partial": partial
        or bool(builds and any(item.test_import_state != "imported" for item in builds)),
        "error_evidence_truncated": len(records) > 100,
    }
    return summary, details, failed_test_ids, fingerprints


def related_failures(session, organization, repository, sha, cutoff, test_ids, fingerprints):
    if not (test_ids or fingerprints):
        return []
    matching_test = select(TestExecution.build_id).where(
        *scope(TestExecution, organization, repository),
        TestExecution.test_case_id.in_(test_ids),
        TestExecution.outcome.in_(("failed", "error")),
        TestExecution.updated_at < cutoff,
    )
    matching_signature = select(SoftwareFailure.build_id).where(
        *scope(SoftwareFailure, organization, repository),
        SoftwareFailure.fingerprint.in_(fingerprints),
        SoftwareFailure.updated_at < cutoff,
        SoftwareFailure.occurred_at < cutoff,
    )
    rows = session.execute(
        select(
            CIBuild,
            CIBuild.id.in_(matching_test).label("same_test"),
            CIBuild.id.in_(matching_signature).label("same_fingerprint"),
        )
        .where(
            *scope(CIBuild, organization, repository),
            CIBuild.commit_sha != sha,
            CIBuild.status == "completed",
            CIBuild.conclusion == "failure",
            CIBuild.updated_at < cutoff,
            CIBuild.updated_at >= cutoff - timedelta(days=90),
            or_(CIBuild.id.in_(matching_test), CIBuild.id.in_(matching_signature)),
        )
        .order_by(CIBuild.updated_at.desc(), CIBuild.id)
        .limit(10)
    ).all()
    return [
        {
            "build_id": build.id,
            "commit_sha": build.commit_sha,
            "run_id": build.external_run_id,
            "attempt": build.attempt,
            "shared_failed_test": same_test,
            "shared_failure_fingerprint": same_fingerprint,
        }
        for build, same_test, same_fingerprint in rows
    ]


def assess(
    session,
    model,
    policy,
    thresholds_supported,
    organization,
    repository,
    sha,
    cutoff,
    prediction_cutoff,
    structural,
    structure_issue,
    coverage,
    logs,
):
    prediction = release_prediction(
        session, model, organization, repository, sha, prediction_cutoff
    )
    summary, details, test_ids, fingerprints = observed(
        session, organization, repository, sha, cutoff, structural, logs
    )
    failed = [
        build
        for build in details.values()
        if build["conclusion"] == "failure" or build["failed_tests"]
    ]
    hypotheses = diagnose(failed, structural)
    similar_cutoff = min((build["observed_at"] for build in failed), default=cutoff)
    similar = related_failures(
        session, organization, repository, sha, similar_cutoff, test_ids, fingerprints
    )
    if coverage and (coverage["observed_at"] >= cutoff or coverage["build_id"] not in details):
        raise ValueError(
            "Coverage must be observed before assessment for a completed release build"
        )
    category, reasons = classify(
        policy, prediction, structural, summary, coverage, thresholds_supported
    )
    public_builds = [
        {key: value for key, value in build.items() if key != "error_inputs"}
        | {"error_evidence_sources": len(build["error_inputs"])}
        for build in details.values()
    ]
    return {
        "commit_sha": sha,
        "category": category,
        "reasons": reasons,
        "prediction": prediction,
        "probability_band": probability_band(policy, prediction),
        "structure": structural,
        "structure_issue": structure_issue,
        "test_summary": summary,
        "builds": public_builds,
        "coverage": coverage,
        "historical_similar_failures": similar,
        "root_cause_hypotheses": hypotheses,
        "confirmed_diagnoses": [],
        "diagnosis_status": (
            "hypotheses_only"
            if hypotheses
            else "insufficient_evidence"
            if failed or summary["known_failure_in_build_window"]
            else "no_observed_failure"
        ),
        "recommended_actions": recommended_actions(
            category, reasons, structural, similar, hypotheses
        ),
    }


def known_commits(session, organization, repository, shas, cutoff):
    return dict(
        session.execute(
            select(Commit.sha, Commit.committed_at).where(
                *scope(Commit, organization, repository),
                Commit.sha.in_(shas),
                Commit.committed_at < cutoff,
                Commit.created_at < cutoff,
            )
        )
        .tuples()
        .all()
    )


def probability_band(policy, prediction):
    probability = prediction.get("failure_probability")
    if probability is None:
        return None
    if probability >= policy.high_probability:
        return "high"
    return "moderate" if probability >= policy.low_probability else "low"
