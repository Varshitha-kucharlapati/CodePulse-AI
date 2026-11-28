"""Run CodePulse analysis engines with the exact revisions from a signed delivery."""

import os
from datetime import timedelta
from itertools import islice
from time import perf_counter

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from xgboost.core import XGBoostError

from backend.analysis.dependencies import analyze
from backend.analysis.engine import compare
from backend.analysis.git import AnalysisError
from backend.database.models import GitHubInstallation, Repository
from backend.database.session import organization_session
from backend.features import build_features
from backend.features.schema import instant, iso, valid_sha
from backend.github.automation.delivery import authorized_installation
from backend.github.automation.queue import MAX_ATTEMPTS, checkpoint
from backend.github.automation.source import FULL_NAME, source_objects
from backend.github.client import GitHubError
from backend.github.collect import Snapshot
from backend.github.collect import iso as github_iso
from backend.github.store import SnapshotWriter
from backend.mlops.deployment import resolve
from backend.prediction.explanations import local
from backend.prediction.runtime import eligible, load_model
from backend.prediction.service import save_prediction
from backend.regression.engine import optimize
from backend.regression.routes import Budget, inventory, load_history


def bound_repository(engine, job):
    with organization_session(engine, job["organization_id"], None) as session:
        repo = session.scalar(
            select(Repository).filter_by(
                id=job["repository_id"],
                organization_id=job["organization_id"],
            )
        )
        installation = session.get(GitHubInstallation, repo.installation_id) if repo else None
        if (
            installation is None
            or installation.suspended_at is not None
            or installation.github_installation_id != job["installation_number"]
            or not authorized_installation(job["organization_id"], job["installation_number"])
        ):
            raise GitHubError("installation_not_authorized", 403)
        return repo


def import_commit(engine, repo, client, root, sha):
    commit = client.get(f"{root}/commits/{sha}")
    if not isinstance(commit, dict) or commit.get("sha") != sha:
        raise GitHubError("invalid_upstream_commit")
    snapshot = Snapshot({})
    snapshot.commits[sha] = commit
    with organization_session(engine, repo.organization_id, None) as session:
        SnapshotWriter(session, repo).commits(snapshot)


def history(client, root, repo, job):
    cutoff = job["created_at"]
    first = cutoff - timedelta(days=30)
    runs = list(
        islice(
            client.pages(
                root + "/actions/runs",
                key="workflow_runs",
                status="completed",
                created=f"{github_iso(first)}..{github_iso(cutoff)}",
            ),
            201,
        )
    )
    records = {}
    for run in runs[:200]:
        if not isinstance(run, dict) or run.get("status") != "completed":
            continue
        sha, conclusion = run.get("head_sha"), run.get("conclusion")
        if not valid_sha(sha) or sha == job["head_sha"] or conclusion not in {"success", "failure"}:
            continue
        try:
            started = instant(run.get("run_started_at"))
            completed = instant(run.get("updated_at"))
            identifier = f"{int(run['id'])}:{int(run['run_attempt'])}"
        except (ValueError, TypeError, KeyError):
            continue
        if not first <= started <= completed < cutoff:
            continue
        records[identifier] = {
            "id": identifier,
            "kind": "build",
            "repository": str(repo.id),
            "sha": sha,
            "occurred_at": iso(started),
            "available_at": iso(completed),
            "value": int(conclusion == "failure"),
        }
    return list(records.values()), len(runs) > 200


def prediction(session, repo, job, records):
    row = build_features(
        {
            "id": str(job["id"]),
            "repository": str(repo.id),
            "sha": job["head_sha"],
            "prediction_at": iso(job["created_at"]),
            "history": records,
        }
    )["commit"]
    if not eligible(row):
        return {
            "status": "insufficient_data",
            "reason": "no_verified_prior_build_outcome_in_window",
        }
    try:
        fallback = load_model()
    except (OSError, ValueError, KeyError, TypeError, EOFError, ImportError, XGBoostError):
        fallback = None
    model = resolve(session, fallback)
    if model is None:
        return {"status": "unavailable", "reason": "trained_model_not_loaded"}
    start = perf_counter()
    result = model.predict(row)
    latency = (perf_counter() - start) * 1000
    evidence = local(model, row, result, records)
    identifier = save_prediction(
        session, repo.id, model, row, result, evidence, latency=latency, source="github"
    )
    return result | {
        "prediction_id": identifier,
        "prediction_at": row["prediction_at"],
        "explanation": evidence,
    }


def run_analysis(connection, engine, repo, job, client):
    metadata = client.get(f"/repositories/{repo.github_repository_id}")
    if not isinstance(metadata, dict) or metadata.get("id") != repo.github_repository_id:
        raise GitHubError("repository_identity_changed", 409)
    full_name = metadata.get("full_name")
    if (
        not isinstance(full_name, str)
        or not FULL_NAME.fullmatch(full_name)
        or full_name.rsplit("/", 1)[-1] in {".", ".."}
    ):
        raise GitHubError("invalid_repository_identity")
    root = f"/repos/{full_name}"
    import_commit(engine, repo, client, root, job["head_sha"])
    gaps = []
    source, impact, tests = None, None, None
    if job["base_sha"] is None:
        gaps.append("new_branch_without_base")
    else:
        try:
            with source_objects(job, full_name, client.token) as path:
                source = compare(path, job["base_sha"], job["head_sha"])
                graph = analyze(path, job["base_sha"], job["head_sha"])
                with organization_session(engine, repo.organization_id, None) as session:
                    cases, observations = load_history(
                        session,
                        repo.id,
                        job["head_sha"],
                        job["created_at"],
                    )
                budget = Budget(
                    base_sha=job["base_sha"],
                    head_sha=job["head_sha"],
                    budget_ms=int(os.getenv("CODEPULSE_GITHUB_TEST_BUDGET_MS", "60000")),
                )
                candidates, affected = inventory(
                    graph, cases, observations, budget, job["created_at"]
                )
                tests = optimize(
                    candidates,
                    job["created_at"],
                    affected,
                    budget.budget_ms,
                    budget.unknown_duration_ms,
                )
                impact = {
                    side: {
                        key: graph[side][key]
                        for key in (
                            "changed",
                            "affected",
                            "associated_tests",
                            "gaps",
                            "circular_groups",
                        )
                    }
                    for side in ("base", "head")
                }
        except AnalysisError as error:
            gaps.append(str(error))
        except GitHubError as error:
            if error.code != "source_fetch_failed" or job["attempts"] < MAX_ATTEMPTS:
                raise
            gaps.append(error.code)
        if source and source["status"] == "partial":
            gaps.extend(source["issues"])
        if impact and any(side["gaps"] for side in impact.values()):
            gaps.append("dependency_graph_incomplete")
            if tests:
                tests["uncertainty"].append("dependency_graph_incomplete")
                tests["wider_testing_recommended"] = True
    try:
        outcomes, capped = history(client, root, repo, job)
        if capped:
            # A truncated window can materially change the failure-rate feature.
            gaps.append("workflow_history_limit")
            outcomes = []
    except GitHubError as error:
        if error.code in {"rate_limited", "temporary_upstream"}:
            raise
        gaps.append("workflow_history_" + error.code)
        outcomes = []
    with organization_session(connection, repo.organization_id, None) as session:
        # Keep the report, feature snapshot, prediction and explanation in one commit.
        result = jsonable_encoder(
            {
                "github_full_name": full_name,
                "source": source,
                "dependency_impact": impact,
                "test_recommendations": tests,
                "prediction": prediction(session, repo, job, outcomes),
                "limitations": sorted(set(gaps)),
            }
        )
        checkpoint(session, job, result)
    job["result"] = result
