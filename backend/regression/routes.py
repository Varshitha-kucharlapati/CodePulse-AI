import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import case as sql_case
from sqlalchemy import func, or_, select

from backend.analysis.dependencies import analyze
from backend.analysis.git import AnalysisError
from backend.analysis.routes import SHA, Comparison, http_error
from backend.analysis.service import repository_path, require_repository
from backend.api.contracts import TestSelection
from backend.auth.core import rate_limit
from backend.auth.routes import Actor
from backend.database.models import CIBuild, SourceFile, TestCase, TestExecution
from backend.database.session import organization_session
from backend.regression.engine import Candidate, Observation, optimize

router = APIRouter(
    prefix="/organizations/{organization_id}/repositories/{repository_id}",
    tags=["regression test selection"],
)


class CoverageObservation(BaseModel):
    test_id: Annotated[str, Field(max_length=1024)]
    sha: SHA
    available_at: AwareDatetime
    modules: list[Annotated[str, Field(max_length=512)]] = Field(max_length=500)


class Budget(Comparison):
    budget_ms: int = Field(gt=0, le=86_400_000)
    unknown_duration_ms: int = Field(default=30_000, gt=0, le=86_400_000)
    mandatory_test_ids: set[Annotated[str, Field(max_length=1024)]] = Field(
        default_factory=set, max_length=500
    )
    critical_modules: set[Annotated[str, Field(max_length=512)]] = Field(
        default_factory=set, max_length=500
    )
    historical_coverage: list[CoverageObservation] = Field(default_factory=list, max_length=2000)


def load_history(session, repository, head, now):
    cases = session.execute(
        select(TestCase, SourceFile.path)
        .outerjoin(SourceFile, SourceFile.id == TestCase.source_file_id)
        .where(TestCase.repository_id == repository, TestCase.created_at <= now)
    ).all()
    # The imported completion timestamp is optional. An observed completed build and
    # its test receipt still establish a conservative availability time.
    available = func.greatest(TestExecution.updated_at, CIBuild.updated_at, CIBuild.finished_at)
    sha = func.coalesce(
        CIBuild.commit_sha,
        sql_case((CIBuild.provider == "github_actions", CIBuild.github_run["head_sha"].astext)),
    )
    recent = (
        select(
            TestExecution.test_case_id.label("test_id"),
            sha.label("sha"),
            available.label("available_at"),
            TestExecution.outcome,
            TestExecution.duration_ms,
            func.row_number()
            .over(
                partition_by=TestExecution.test_case_id,
                order_by=(available.desc(), TestExecution.id.desc()),
            )
            .label("rank"),
        )
        .join(CIBuild, CIBuild.id == TestExecution.build_id)
        .where(
            TestExecution.repository_id == repository,
            or_(CIBuild.status == "completed", CIBuild.finished_at.is_not(None)),
            sha.op("~")(r"^([a-f0-9]{40}|[a-f0-9]{64})$"),
            sha != head,
            available < now,
            TestExecution.outcome.in_(("passed", "failed", "error")),
        )
        .subquery()
    )
    history = defaultdict(list)
    for row in session.execute(select(recent).where(recent.c.rank <= 100)):
        history[row.test_id].append(
            Observation(row.sha, row.available_at, row.outcome, row.duration_ms)
        )
    return cases, history


def inventory(graph, cases, history, payload, now):
    head = graph["head"]
    modules = {node["id"]: node for node in head["nodes"] if node["kind"] == "module"}
    tests = {m: n for m, n in modules.items() if n["test"]}
    by_path = {node["path"]: m for m, node in tests.items()}
    affected = {row["module"]: row for row in head["affected"]}
    for row in graph["base"]["affected"]:
        module = row["module"]
        if row["impact_score"] > affected.get(module, {}).get("impact_score", -1):
            affected[module] = row
    dependencies = defaultdict(set)
    for revision in graph.values():
        if not isinstance(revision, dict):
            continue
        for module, names in revision["tests_by_module"].items():
            for name in names:
                dependencies[name].add(module)
    coverage = {}
    for observation in sorted(payload.historical_coverage, key=lambda record: record.available_at):
        if observation.available_at >= now or observation.sha == payload.head_sha:
            raise HTTPException(422, "Coverage must predate selection and come from another commit")
        coverage[observation.test_id] = tuple(sorted(set(observation.modules)))
    candidates = []
    matched = set()
    for case, path in cases:
        key = str(case.id)
        name = case.name
        module = by_path.get(path)
        if case.framework == "junit" and case.external_key.startswith("["):
            try:
                classname, _ = json.loads(case.external_key)
                module = module or next(
                    (m for m in classname_prefixes(classname) if m in tests), None
                )
            except (ValueError, AttributeError, TypeError):
                pass
        if module:
            matched.add(module)
        candidates.append(
            Candidate(
                key,
                name,
                tuple(history[case.id]),
                tuple(sorted(dependencies[module])),
                coverage.get(key, ()),
                key in payload.mandatory_test_ids,
            )
        )
    # Untracked Python tests can be scheduled by pytest node ID.
    symbols = defaultdict(list)
    for node in head["nodes"]:
        if node["kind"] != "function" or node["module"] not in tests:
            continue
        suffix = node["id"].removeprefix(node["module"] + ".")
        parts = suffix.split(".")
        if parts[-1].startswith("test_") and (
            len(parts) == 1 or (len(parts) == 2 and parts[0].startswith("Test"))
        ):
            symbols[node["module"]].append("::".join(parts))
    for module in sorted(tests.keys() - matched):
        path = tests[module]["path"]
        selectors = [f"{path}::{symbol}" for symbol in sorted(symbols[module])] or [path]
        for key in selectors:
            candidates.append(
                Candidate(
                    key,
                    key,
                    dependencies=tuple(sorted(dependencies[module])),
                    coverage=coverage.get(key, ()),
                    mandatory=key in payload.mandatory_test_ids,
                )
            )
    known = {candidate.key for candidate in candidates}
    if (payload.mandatory_test_ids | coverage.keys()) - known:
        raise HTTPException(422, "A mandatory or coverage test ID is absent from the inventory")
    return candidates, affected


def classname_prefixes(classname):
    while classname:
        yield classname
        classname = classname.rpartition(".")[0]


@router.post("/test-recommendations", response_model=TestSelection)
@router.post("/regression-selection", response_model=TestSelection, include_in_schema=False)
def recommend(
    organization_id: UUID,
    repository_id: UUID,
    payload: Budget,
    request: Request,
    actor: Actor,
):
    rate_limit(request, "regression_selection", 15, identity=str(actor.user_id))
    now = datetime.now(UTC)
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            require_repository(session, organization_id, repository_id)
            cases, history = load_history(session, repository_id, payload.head_sha, now)
        graph = analyze(
            repository_path(organization_id, repository_id), payload.base_sha, payload.head_sha
        )
        candidates, affected = inventory(graph, cases, history, payload, now)
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None
    result = optimize(
        candidates,
        now,
        affected,
        payload.budget_ms,
        payload.unknown_duration_ms,
        payload.critical_modules,
    )
    if graph["head"]["gaps"] or graph["base"]["gaps"]:
        result["uncertainty"].append("dependency_graph_incomplete")
        result["wider_testing_recommended"] = True
        if result["omitted_count"]:
            result["estimated_wider_budget_ms"] = result["estimated_suite_ms"]
    return {
        **result,
        "base_sha": payload.base_sha,
        "head_sha": payload.head_sha,
        "as_of": now,
        "inventory_size": len(candidates),
        "model_status": "no_validated_test_level_model",
        "coverage_source": "caller_supplied_historical_observations",
    }
