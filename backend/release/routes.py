import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from backend.analysis.git import AnalysisError
from backend.analysis.routes import SHA, http_error
from backend.analysis.service import require_repository
from backend.api.contracts import ReleaseAssessment
from backend.auth.core import rate_limit
from backend.auth.organizations import normalized_role
from backend.auth.routes import Actor
from backend.database.session import organization_session
from backend.mlops.deployment import resolve
from backend.prediction.routes import ROLES
from backend.release.engine import POLICY_VERSION, Policy
from backend.release.service import assess, known_commits, structure

router = APIRouter(
    prefix="/organizations/{organization_id}/repositories/{repository_id}",
    tags=["release risk"],
)
DEFAULT_VALIDATION = Path(__file__).with_name("threshold-validation.json")


class Coverage(BaseModel):
    build_id: UUID
    line_fraction: float = Field(ge=0, le=1)
    observed_at: AwareDatetime


class LogExcerpt(BaseModel):
    build_id: UUID
    excerpt: str = Field(min_length=1, max_length=24_000)


class Comparison(BaseModel):
    current_sha: SHA
    previous_sha: SHA
    previous_base_sha: SHA | None = None
    current_coverage: Coverage | None = None
    previous_coverage: Coverage | None = None
    current_log_excerpts: list[LogExcerpt] = Field(default_factory=list, max_length=4)
    policy: Policy = Field(default_factory=Policy)

    @model_validator(mode="after")
    def distinct(self):
        shas = [self.current_sha, self.previous_sha]
        if self.previous_base_sha:
            shas.append(self.previous_base_sha)
        if len(shas) != len(set(shas)):
            raise ValueError("Release comparison requires distinct commit SHAs")
        return self


def threshold_validation(model, policy):
    if model is None:
        return {"status": "model_unavailable"}
    try:
        path = Path(os.getenv("CODEPULSE_RELEASE_VALIDATION") or DEFAULT_VALIDATION)
        report = json.loads(path.read_text(encoding="utf-8"))
        if (
            report["model_version"] == model.metadata["model_version"]
            and report["model_artifact_checksums"] == model.metadata["sha256"]
            and report["policy_version"] == POLICY_VERSION
            and report["policy"] == policy.model_dump()
        ):
            return {"status": "historically_evaluated", **report}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {"status": "thresholds_without_matching_validation"}


def change(current, previous, key):
    now, prior = current["prediction"].get(key), previous["prediction"].get(key)
    return now - prior if now is not None and prior is not None else None


@router.post("/release-risk", response_model=ReleaseAssessment[Policy])
def compare_release(
    organization_id: UUID,
    repository_id: UUID,
    payload: Comparison,
    request: Request,
    actor: Actor,
):
    rate_limit(request, "release_risk", 10, identity=str(actor.user_id))
    cutoff = datetime.now(UTC)
    scope = (organization_id, repository_id)
    engine = request.app.state.auth_engine
    shas = {payload.current_sha, payload.previous_sha}
    if payload.previous_base_sha:
        shas.add(payload.previous_base_sha)
    try:
        with organization_session(engine, organization_id, actor.user_id) as session:
            require_repository(session, *scope)
            if normalized_role(session.info["role"]) not in ROLES:
                raise HTTPException(403, "Release assessment permission required")
            model = resolve(session, request.app.state.ci_model)
            commits = known_commits(session, *scope, shas, cutoff)
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None
    if commits.keys() != shas:
        raise HTTPException(422, "Release comparison requires imported commits")
    if commits[payload.previous_sha] > commits[payload.current_sha] or (
        payload.previous_base_sha
        and commits[payload.previous_base_sha] > commits[payload.previous_sha]
    ):
        raise HTTPException(422, "Previous releases must precede current releases")

    validation = threshold_validation(model, payload.policy)
    thresholds_supported = validation.get("ordered_observed_failure_rates", False) is True
    current_structure = structure(*scope, payload.previous_sha, payload.current_sha)
    previous_structure = structure(*scope, payload.previous_base_sha, payload.previous_sha)
    try:
        with organization_session(engine, organization_id, actor.user_id) as session:
            require_repository(session, *scope)
            if normalized_role(session.info["role"]) not in ROLES:
                raise HTTPException(403, "Release assessment permission required")
            current = assess(
                session,
                model,
                payload.policy,
                thresholds_supported,
                *scope,
                payload.current_sha,
                cutoff,
                cutoff,
                *current_structure,
                payload.current_coverage.model_dump() if payload.current_coverage else None,
                payload.current_log_excerpts,
            )
            previous = assess(
                session,
                model,
                payload.policy,
                thresholds_supported,
                *scope,
                payload.previous_sha,
                cutoff,
                commits[payload.previous_sha],
                *previous_structure,
                payload.previous_coverage.model_dump() if payload.previous_coverage else None,
                [],
            )
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None
    except ValueError as error:
        # Both input evidence validations use fixed messages.
        if str(error).startswith(("Coverage must", "Log excerpts require")):
            raise HTTPException(422, str(error)) from None
        raise
    return {
        "assessment_at": cutoff,
        "decision_mode": "advisory",
        "policy_version": POLICY_VERSION,
        "policy": payload.policy,
        "threshold_validation": validation,
        "current": current,
        "previous": previous,
        "comparison": {
            "failure_probability_delta": change(current, previous, "failure_probability"),
            "failed_test_record_delta": (
                current["test_summary"]["failed_tests"] - previous["test_summary"]["failed_tests"]
                if all(
                    item["test_summary"]["executed_tests"] and not item["test_summary"]["partial"]
                    for item in (current, previous)
                )
                else None
            ),
            "line_coverage_delta": (
                current["coverage"]["line_fraction"] - previous["coverage"]["line_fraction"]
                if current["coverage"] and previous["coverage"]
                else None
            ),
            "affected_module_delta": (
                current["structure"]["affected_module_count"]
                - previous["structure"]["affected_module_count"]
                if current["structure"] and previous["structure"]
                else None
            ),
        },
    }
