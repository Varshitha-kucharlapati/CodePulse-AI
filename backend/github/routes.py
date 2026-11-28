from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from backend.api.contracts import RepositoryResponse
from backend.auth.core import rate_limit
from backend.auth.routes import Actor
from backend.database.session import organization_session
from backend.github.client import GitHubError
from backend.github.service import connect, get_repository, summarize, synchronize

router = APIRouter(prefix="/organizations/{organization_id}/github", tags=["github"])
legacy = APIRouter(prefix=router.prefix, tags=["github"])


class ConnectionInput(BaseModel):
    owner: Annotated[
        str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")
    ]
    name: Annotated[
        str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    ]
    installation_id: Annotated[int, Field(gt=0, lt=2**63)] | None = None


class SyncInput(BaseModel):
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    budget: Annotated[int, Field(ge=12, le=200)] = 48


def as_http(error):
    if isinstance(error, PermissionError):
        return HTTPException(403, "GitHub integration permission required")
    status = error.status
    if error.code == "rate_limited":
        status = 429
    elif status not in {403, 404, 409, 422}:
        status = 502
    return HTTPException(
        status,
        {"code": error.code, "upstream_status": error.status},
        headers={"Retry-After": str(error.retry_after)} if error.retry_after else None,
    )


@router.post("/repositories", status_code=201, response_model=RepositoryResponse)
def connect_repository(
    organization_id: UUID, payload: ConnectionInput, request: Request, actor: Actor
):
    if payload.name in (".", ".."):
        raise HTTPException(422, "Invalid repository name")
    rate_limit(request, "github_connect", 20, identity=str(actor.user_id))
    try:
        return connect(
            request.app.state.auth_engine,
            organization_id,
            actor.user_id,
            payload.owner,
            payload.name,
            payload.installation_id,
        )
    except (PermissionError, GitHubError) as error:
        raise as_http(error) from None


@router.get("/repositories/{repository_id}", response_model=RepositoryResponse)
def repository_status(organization_id: UUID, repository_id: UUID, request: Request, actor: Actor):
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            return summarize(get_repository(session, organization_id, repository_id))
    except (PermissionError, GitHubError) as error:
        raise as_http(error) from None


@legacy.post("/repositories/{repository_id}/sync")
def sync_repository(
    organization_id: UUID,
    repository_id: UUID,
    payload: SyncInput,
    request: Request,
    response: Response,
    actor: Actor,
):
    rate_limit(request, "github_sync", 12, identity=str(actor.user_id))
    try:
        report = synchronize(
            request.app.state.auth_engine,
            organization_id,
            actor.user_id,
            repository_id,
            since=payload.since,
            until=payload.until,
            budget=payload.budget,
        )
    except (PermissionError, GitHubError) as error:
        raise as_http(error) from None
    if report["retry_after"]:
        response.headers["Retry-After"] = str(report["retry_after"])
    return report
