from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select

from backend.api.contracts import CIPrediction
from backend.api.errors import problem
from backend.auth.core import rate_limit
from backend.auth.organizations import normalized_role
from backend.auth.routes import Actor
from backend.database.models import CIBuild, Commit, Repository
from backend.database.session import organization_session
from backend.features import build_features
from backend.features.schema import instant, iso, valid_sha
from backend.mlops.deployment import resolve
from backend.prediction.explanations import local
from backend.prediction.runtime import TASK, eligible
from backend.prediction.service import save_prediction

router = APIRouter(
    prefix="/organizations/{organization_id}/repositories/{repository_id}/predictions",
    tags=["predictions"],
)
SHA = Annotated[str, StringConstraints(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]
ROLES = {"developer", "engineering_manager", "administrator"}
MAX_HISTORY = 2000


class RequestBody(BaseModel):
    commit_sha: SHA


def outcome_history(session, organization, repository, sha, cutoff):
    rows = list(
        session.scalars(
            select(CIBuild)
            .where(
                CIBuild.organization_id == organization,
                CIBuild.repository_id == repository,
                CIBuild.provider == "github_actions",
                CIBuild.status == "completed",
                CIBuild.conclusion.in_(("success", "failure")),
                CIBuild.updated_at >= cutoff - timedelta(days=30),
                CIBuild.updated_at < cutoff,
                CIBuild.github_run["head_sha"].astext != sha,
            )
            .order_by(CIBuild.updated_at.desc(), CIBuild.id)
            .limit(MAX_HISTORY + 1)
        )
    )
    if len(rows) > MAX_HISTORY:
        return None
    records = []
    for row in rows:
        if not isinstance(row.github_run, dict):
            continue
        data = row.github_run
        try:
            started, finished = instant(data.get("run_started_at")), instant(data.get("updated_at"))
        except ValueError:
            continue
        commit = data.get("head_sha")
        if not valid_sha(commit) or (row.commit_sha and commit != row.commit_sha):
            continue
        known = max(row.updated_at, finished)
        if not cutoff - timedelta(days=30) <= started <= finished <= known < cutoff:
            continue
        records.append(
            {
                "id": f"{row.external_run_id}:{row.attempt}",
                "kind": "build",
                "repository": str(repository),
                "sha": commit,
                "occurred_at": iso(started),
                "available_at": iso(known),
                "value": int(row.conclusion == "failure"),
            }
        )
    return records


def refusal(request, status, reason, code):
    return problem(
        request, code, code=reason, extra={"status": status, "task": TASK, "reason": reason}
    )


@router.post("/ci-failure", response_model=CIPrediction)
def ci_failure(
    organization_id: UUID, repository_id: UUID, payload: RequestBody, request: Request, actor: Actor
):
    rate_limit(request, "ci_prediction", 90, identity=str(actor.user_id))
    cutoff = datetime.now(UTC)
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            if normalized_role(session.info["role"]) not in ROLES:
                raise PermissionError
            repo = session.scalar(
                select(Repository.id).where(
                    Repository.organization_id == organization_id,
                    Repository.id == repository_id,
                )
            )
            if repo is None:
                raise HTTPException(404, "Repository not found")
            model = resolve(session, request.app.state.ci_model)
            if model is None:
                return refusal(request, "unavailable", "trained_model_not_loaded", 503)
            known = session.scalar(
                select(Commit.id).where(
                    Commit.organization_id == organization_id,
                    Commit.repository_id == repository_id,
                    Commit.sha == payload.commit_sha,
                    Commit.committed_at < cutoff,
                    Commit.created_at < cutoff,
                )
            )
            if known is None:
                return refusal(
                    request, "insufficient_data", "commit_not_imported_or_not_yet_available", 422
                )
            history = outcome_history(
                session, organization_id, repository_id, payload.commit_sha, cutoff
            )
    except PermissionError:
        raise HTTPException(403, "CI prediction permission required") from None
    if history is None:
        return refusal(request, "unavailable", "history_limit_exceeded", 503)
    row = build_features(
        {
            "id": payload.commit_sha,
            "repository": str(repository_id),
            "sha": payload.commit_sha,
            "prediction_at": iso(cutoff),
            "history": history,
        }
    )["commit"]
    if not eligible(row):
        return refusal(
            request, "insufficient_data", "no_verified_prior_build_outcome_in_window", 422
        )
    start = perf_counter()
    prediction = model.predict(row)
    latency = (perf_counter() - start) * 1000
    explanation = local(model, row, prediction, history)
    with organization_session(
        request.app.state.auth_engine, organization_id, actor.user_id
    ) as session:
        if normalized_role(session.info["role"]) not in ROLES:
            raise HTTPException(403, "CI prediction permission required")
        prediction_id = save_prediction(
            session,
            repository_id,
            model,
            row,
            prediction,
            explanation,
            latency=latency,
            source="api",
        )
    return prediction | {
        "prediction_id": prediction_id,
        "explanation": explanation,
        "global_importance": model.global_importance,
        "commit_sha": payload.commit_sha,
        "prediction_at": iso(cutoff),
        "repository_id": repository_id,
    }
