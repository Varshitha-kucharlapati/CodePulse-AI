from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from backend.analysis.dependencies import analyze
from backend.analysis.git import AnalysisError
from backend.analysis.service import (
    analyze_comparison,
    get_comparison,
    repository_path,
    require_repository,
)
from backend.api.contracts import DependencyComparison, SourceComparison
from backend.auth.core import rate_limit
from backend.auth.routes import Actor
from backend.database.session import organization_session

router = APIRouter(
    prefix="/organizations/{organization_id}/repositories/{repository_id}/analysis",
    tags=["source analysis"],
)
SHA = Annotated[str, StringConstraints(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]


class Comparison(BaseModel):
    base_sha: SHA
    head_sha: SHA


def http_error(error):
    if isinstance(error, PermissionError):
        return HTTPException(403, "Source analysis permission required")
    code = str(error)
    status = {
        "analysis_not_found": 404,
        "repository_not_found": 404,
        "invalid_commit": 422,
        "git_object_unavailable": 422,
        "source_not_configured": 409,
        "source_unavailable": 409,
        "time_limit": 503,
    }.get(code, 503)
    return HTTPException(status, {"code": code})


@router.post("", response_model=SourceComparison, response_model_exclude_unset=True)
def create(
    organization_id: UUID, repository_id: UUID, payload: Comparison, request: Request, actor: Actor
):
    rate_limit(request, "source_analysis", 15, identity=str(actor.user_id))
    try:
        return analyze_comparison(
            request.app.state.auth_engine,
            organization_id,
            actor.user_id,
            repository_id,
            payload.base_sha,
            payload.head_sha,
        )
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None


@router.get("", response_model=SourceComparison, response_model_exclude_unset=True)
def read(
    organization_id: UUID,
    repository_id: UUID,
    base_sha: SHA,
    head_sha: SHA,
    request: Request,
    actor: Actor,
):
    try:
        return get_comparison(
            request.app.state.auth_engine,
            organization_id,
            actor.user_id,
            repository_id,
            base_sha,
            head_sha,
        )
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None


@router.post(
    "/dependency-graph", response_model=DependencyComparison, response_model_exclude_unset=True
)
def dependency_graph(
    organization_id: UUID, repository_id: UUID, payload: Comparison, request: Request, actor: Actor
):
    rate_limit(request, "dependency_graph", 15, identity=str(actor.user_id))
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            require_repository(session, organization_id, repository_id)
        return analyze(
            repository_path(organization_id, repository_id), payload.base_sha, payload.head_sha
        )
    except (AnalysisError, PermissionError) as error:
        raise http_error(error) from None
