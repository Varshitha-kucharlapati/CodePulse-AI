from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from backend.api.dependencies import Database
from backend.auth.organizations import normalized_role
from backend.auth.routes import Actor
from backend.database.models import BackgroundJob
from backend.database.session import organization_session
from backend.github.client import GitHubError
from backend.github.routes import SyncInput, as_http
from backend.github.service import SYNC_ROLES, check_role, get_repository
from backend.jobs.service import enqueue

router = APIRouter(prefix="/organizations/{organization_id}", tags=["background jobs"])
ACCEPTED = {
    202: {
        "headers": {
            "Location": {"description": "Job status URL", "schema": {"type": "string"}},
            "Retry-After": {
                "description": "Suggested polling delay in seconds",
                "schema": {"type": "integer"},
            },
        }
    },
}


class Job(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    repository_id: UUID | None
    kind: Literal["repository_sync", "model_training"]
    status: Literal["queued", "running", "succeeded", "failed"]
    requested_by: UUID
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    result: dict | None
    error_code: str | None


def location(response, organization_id, job):
    response.headers["Location"] = f"/api/v1/organizations/{organization_id}/jobs/{job.id}"
    response.headers["Retry-After"] = "2"


@router.post(
    "/github/repositories/{repository_id}/sync",
    status_code=202,
    response_model=Job,
    responses=ACCEPTED,
)
def sync(
    organization_id: UUID,
    repository_id: UUID,
    payload: SyncInput,
    database: Database,
    actor: Actor,
    response: Response,
):
    if payload.until and (not payload.since or payload.since > payload.until):
        raise HTTPException(422, "A valid start is required for a bounded synchronization")
    try:
        with organization_session(database, organization_id, actor.user_id) as session:
            check_role(session, SYNC_ROLES)
            get_repository(session, organization_id, repository_id)
            job = enqueue(
                session,
                "repository_sync",
                f"sync:{repository_id}",
                payload.model_dump(mode="json"),
                repository_id,
            )
            location(response, organization_id, job)
            return job
    except (PermissionError, GitHubError) as error:
        raise as_http(error) from None


@router.post("/models/training-jobs", status_code=202, response_model=Job, responses=ACCEPTED)
def train(organization_id: UUID, database: Database, actor: Actor, response: Response):
    with organization_session(database, organization_id, actor.user_id) as session:
        if normalized_role(session.info["role"]) != "administrator":
            raise HTTPException(403, "Administrator permission required")
        job = enqueue(session, "model_training", "train:ci", {})
        location(response, organization_id, job)
        return job


@router.get("/jobs/{job_id}", response_model=Job)
def status(
    organization_id: UUID, job_id: Annotated[UUID, Path()], database: Database, actor: Actor
):
    with organization_session(database, organization_id, actor.user_id) as session:
        job = session.scalar(
            select(BackgroundJob).filter_by(organization_id=organization_id, id=job_id)
        )
        if job is None or (
            normalized_role(session.info["role"]) not in SYNC_ROLES
            or job.kind == "model_training"
            and normalized_role(session.info["role"]) != "administrator"
        ):
            raise HTTPException(404, "Job not found")
        return job
