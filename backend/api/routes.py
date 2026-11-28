from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from backend.analysis.routes import SHA
from backend.api import service
from backend.api.dependencies import Database, active_model
from backend.auth.organizations import TEST_EXECUTION_ROLES, normalized_role
from backend.auth.routes import Actor, UserProfile, get_profile, update_profile
from backend.database.models import (
    CIBuild,
    Commit,
    ModelVersion,
    Notification,
    PullRequest,
    RiskPrediction,
    TestExecution,
)
from backend.database.session import organization_session
from backend.mlops.deployment import resolve

router = APIRouter(tags=["resources"])
ORG = "/organizations/{organization_id}"
REPO = ORG + "/repositories/{repository_id}"

Limit = Annotated[int, Query(ge=1, le=100)]


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID


class Page[T](BaseModel):
    items: list[T]
    next_cursor: UUID | None


class CommitRecord(Record):
    sha: SHA
    message: str
    author_name: str | None
    authored_at: datetime
    committed_at: datetime


class BuildRecord(Record):
    commit_sha: SHA | None
    provider: str
    external_run_id: str
    attempt: int
    status: str
    conclusion: str | None
    started_at: datetime | None
    finished_at: datetime | None
    test_import_state: str | None


class NotificationRecord(Record):
    kind: str
    payload: dict
    created_at: datetime
    read_at: datetime | None


class ModelRecord(Record):
    model_name: str
    version: str
    artifact_digest: str | None
    registry_info: dict | None


class ActiveModel(BaseModel):
    model_version: str
    task: str
    family: str
    schema_version: str
    threshold: float
    validation: dict
    global_importance: dict | None


class ExplanationRecord(Record):
    prediction_id: UUID
    method: str
    version: str
    result: dict


class PredictionRecord(Record):
    commit_sha: SHA
    model_version_id: UUID
    risk_score: float
    created_at: datetime


class ExecutionRecord(Record):
    test_case_id: UUID
    build_id: UUID
    outcome: str
    duration_ms: int | None
    executed_at: datetime | None


router.add_api_route("/users/me", get_profile, methods=["GET"], response_model=UserProfile)
router.add_api_route("/users/me", update_profile, methods=["PATCH"], response_model=UserProfile)


@router.get(REPO + "/commits", response_model=Page[CommitRecord])
def commits(
    organization_id: UUID,
    repository_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        return service.page(session, Commit, limit=limit, after=after, repository_id=repository_id)


@router.get(REPO + "/commits/{sha}", response_model=CommitRecord)
def commit(organization_id: UUID, repository_id: UUID, sha: SHA, database: Database, actor: Actor):
    with organization_session(database, organization_id, actor.user_id) as session:
        return service.commit_for_sha(session, repository_id, sha)


@router.get(REPO + "/builds", response_model=Page[BuildRecord])
def builds(
    organization_id: UUID,
    repository_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
    commit_sha: SHA | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        filters = {"commit_sha": commit_sha} if commit_sha else {}
        return service.page(
            session, CIBuild, limit=limit, after=after, repository_id=repository_id, **filters
        )


@router.get(REPO + "/builds/{build_id}/tests", response_model=Page[ExecutionRecord])
def build_tests(
    organization_id: UUID,
    repository_id: UUID,
    build_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    from sqlalchemy import select

    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        if normalized_role(session.info["role"]) not in TEST_EXECUTION_ROLES:
            raise HTTPException(403, "Test execution permission required")
        if (
            session.scalar(
                select(CIBuild.id).filter_by(
                    organization_id=organization_id,
                    repository_id=repository_id,
                    id=build_id,
                )
            )
            is None
        ):
            raise HTTPException(404, "Build not found")
        return service.page(
            session,
            TestExecution,
            limit=limit,
            after=after,
            repository_id=repository_id,
            build_id=build_id,
        )


@router.get(REPO + "/predictions", response_model=Page[PredictionRecord])
def predictions(
    organization_id: UUID,
    repository_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    from backend.auth.organizations import normalized_role
    from backend.prediction.routes import ROLES

    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        if normalized_role(session.info["role"]) not in ROLES:
            raise HTTPException(403, "Prediction permission required")
        return service.page(
            session, RiskPrediction, limit=limit, after=after, repository_id=repository_id
        )


@router.get(
    REPO + "/predictions/{prediction_id}/explanations", response_model=list[ExplanationRecord]
)
def explanations(
    organization_id: UUID,
    repository_id: UUID,
    prediction_id: UUID,
    database: Database,
    actor: Actor,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        return service.explanation(session, repository_id, prediction_id)


@router.get(ORG + "/notifications", response_model=Page[NotificationRecord])
def notifications(
    organization_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        return service.page(
            session, Notification, limit=limit, after=after, recipient_id=actor.user_id
        )


@router.put(ORG + "/notifications/{notification_id}/read", response_model=NotificationRecord)
def notification_read(
    organization_id: UUID, notification_id: UUID, database: Database, actor: Actor
):
    with organization_session(database, organization_id, actor.user_id) as session:
        return service.mark_read(session, notification_id)


@router.get(ORG + "/models", response_model=Page[ModelRecord])
def models(
    organization_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        return service.page(session, ModelVersion, limit=limit, after=after)


@router.get(ORG + "/models/active", response_model=ActiveModel)
def deployed_model(
    organization_id: UUID,
    database: Database,
    actor: Actor,
    model: Annotated[object, Depends(active_model)],
):
    with organization_session(database, organization_id, actor.user_id) as session:
        model = resolve(session, model)
        if model is None:
            raise HTTPException(503, {"code": "trained_model_not_loaded"})
        return model.metadata | {"global_importance": model.global_importance}


@router.get(REPO + "/builds/{build_id}", response_model=BuildRecord)
def build(
    organization_id: UUID, repository_id: UUID, build_id: UUID, database: Database, actor: Actor
):
    from sqlalchemy import select

    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        item = session.scalar(
            select(CIBuild).filter_by(
                organization_id=organization_id,
                repository_id=repository_id,
                id=build_id,
            )
        )
        if item is None:
            raise HTTPException(404, "Build not found")
        return item


@router.get(ORG + "/models/{model_id}", response_model=ModelRecord)
def model_version(organization_id: UUID, model_id: UUID, database: Database, actor: Actor):
    from sqlalchemy import select

    with organization_session(database, organization_id, actor.user_id) as session:
        model = session.scalar(
            select(ModelVersion).filter_by(
                organization_id=organization_id,
                id=model_id,
            )
        )
        if model is None:
            raise HTTPException(404, "Model version not found")
        return model


class PullRequestRecord(Record):
    number: int
    title: str
    state: str
    base_ref: str
    head_ref: str
    base_commit_sha: SHA | None
    head_commit_sha: SHA | None
    opened_at: datetime
    github_updated_at: datetime | None


class PullRequestDetail(PullRequestRecord):
    github_files: dict | None


@router.get(REPO + "/pull-requests", response_model=Page[PullRequestRecord])
def pull_requests(
    organization_id: UUID,
    repository_id: UUID,
    database: Database,
    actor: Actor,
    limit: Limit = 50,
    after: UUID | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        return service.page(
            session, PullRequest, limit=limit, after=after, repository_id=repository_id
        )


@router.get(REPO + "/pull-requests/{number}", response_model=PullRequestDetail)
def pull_request(
    organization_id: UUID,
    repository_id: UUID,
    number: int,
    database: Database,
    actor: Actor,
):
    from sqlalchemy import select

    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        row = session.scalar(
            select(PullRequest).filter_by(
                organization_id=organization_id,
                repository_id=repository_id,
                number=number,
            )
        )
        if row is None:
            raise HTTPException(404, "Pull request not found")
        return row


@router.get(REPO + "/predictions/{prediction_id}", response_model=PredictionRecord)
def prediction(
    organization_id: UUID,
    repository_id: UUID,
    prediction_id: UUID,
    database: Database,
    actor: Actor,
):
    from sqlalchemy import select

    from backend.auth.organizations import normalized_role
    from backend.prediction.routes import ROLES

    with organization_session(database, organization_id, actor.user_id) as session:
        service.repository_scope(session, repository_id)
        if normalized_role(session.info["role"]) not in ROLES:
            raise HTTPException(403, "Prediction permission required")
        row = session.scalar(
            select(RiskPrediction).filter_by(
                organization_id=organization_id,
                repository_id=repository_id,
                id=prediction_id,
            )
        )
        if row is None:
            raise HTTPException(404, "Prediction not found")
        return row
