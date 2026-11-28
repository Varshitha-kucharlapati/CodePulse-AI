import json
import os
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import defer
from starlette.concurrency import run_in_threadpool

from backend.api.dependencies import Database
from backend.api.service import repository_scope
from backend.auth.routes import Actor
from backend.database.models import GitHubDelivery
from backend.database.session import organization_session
from backend.github.automation.delivery import MAX_BODY, accept, parse_event, valid_signature

router = APIRouter(tags=["github automation"])
REPO = "/organizations/{organization_id}/repositories/{repository_id}/github-automation"


class Accepted(BaseModel):
    status: str = "accepted"


class DeliverySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    event: str
    head_sha: str
    base_sha: str | None
    pull_number: int | None
    status: str
    attempts: int
    created_at: datetime
    available_at: datetime
    error_code: str | None
    publication: dict


class Report(DeliverySummary):
    result: dict | None


@router.post("/github/webhook", status_code=202, response_model=Accepted)
async def webhook(request: Request, database: Database):
    secret = os.getenv("GITHUB_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(503, {"code": "github_webhook_disabled"})
    signature = request.headers.get("X-Hub-Signature-256", "")
    if len(signature) != 71 or not signature.startswith("sha256=") or not signature.isascii():
        raise HTTPException(401, {"code": "invalid_webhook_signature"})
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, {"code": "webhook_body_limit"})
        body.extend(chunk)
    if not valid_signature(body, signature, secret):
        raise HTTPException(401, {"code": "invalid_webhook_signature"})
    try:
        identity = UUID(request.headers.get("X-GitHub-Delivery", ""))
        event = parse_event(request.headers.get("X-GitHub-Event"), json.loads(body))
    except (ValueError, RecursionError) as error:
        raise HTTPException(422, {"code": "invalid_webhook_payload"}) from error
    if event is not None:
        await run_in_threadpool(accept, database, identity, event)
    return Accepted()


@router.get(REPO, response_model=list[DeliverySummary])
def recent(organization_id: UUID, repository_id: UUID, actor: Actor, database: Database):
    with organization_session(database, organization_id, actor.user_id) as session:
        repository_scope(session, repository_id)
        return list(
            session.scalars(
                select(GitHubDelivery)
                .options(defer(GitHubDelivery.result, raiseload=True))
                .filter_by(
                    organization_id=organization_id,
                    repository_id=repository_id,
                )
                .order_by(GitHubDelivery.created_at.desc(), GitHubDelivery.id)
                .limit(25)
            )
        )


@router.get(REPO + "/{delivery_id}", response_model=Report)
def detail(
    organization_id: UUID, repository_id: UUID, delivery_id: UUID, actor: Actor, database: Database
):
    with organization_session(database, organization_id, actor.user_id) as session:
        result = session.scalar(
            select(GitHubDelivery).filter_by(
                organization_id=organization_id,
                repository_id=repository_id,
                id=delivery_id,
            )
        )
        if result is None:
            raise HTTPException(404, {"code": "github_delivery_not_found"})
        return result
