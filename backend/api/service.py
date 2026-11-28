from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update

from backend.auth.organizations import normalized_role
from backend.database.models import (
    Commit,
    ExplainabilityResult,
    Notification,
    Repository,
    RiskPrediction,
)
from backend.prediction.routes import ROLES


def repository_scope(session, repository):
    if (
        session.scalar(
            select(Repository.id).filter_by(
                organization_id=session.info["organization_id"],
                id=repository,
            )
        )
        is None
    ):
        raise HTTPException(404, "Repository not found")


def page(session, table, *, limit, after, **filters):
    query = select(table).filter_by(organization_id=session.info["organization_id"], **filters)
    if after:
        query = query.where(table.id > after)
    rows = list(session.scalars(query.order_by(table.id).limit(limit + 1)))
    return {"items": rows[:limit], "next_cursor": rows[limit - 1].id if len(rows) > limit else None}


def commit_for_sha(session, repository, sha):
    repository_scope(session, repository)
    row = session.scalar(
        select(Commit).filter_by(
            organization_id=session.info["organization_id"],
            repository_id=repository,
            sha=sha,
        )
    )
    if row is None:
        raise HTTPException(404, "Commit not found")
    return row


def explanation(session, repository, prediction):
    repository_scope(session, repository)
    if normalized_role(session.info["role"]) not in ROLES:
        raise HTTPException(403, "Prediction permission required")
    scope = dict(organization_id=session.info["organization_id"], repository_id=repository)
    if session.scalar(select(RiskPrediction.id).filter_by(**scope, id=prediction)) is None:
        raise HTTPException(404, "Prediction not found")
    return list(
        session.scalars(
            select(ExplainabilityResult)
            .filter_by(
                **scope,
                prediction_id=prediction,
            )
            .order_by(ExplainabilityResult.id)
        )
    )


def mark_read(session, notification: UUID):
    scope = dict(
        organization_id=session.info["organization_id"],
        recipient_id=session.info["actor_id"],
        id=notification,
    )
    item = session.scalar(select(Notification).filter_by(**scope))
    if item is None:
        raise HTTPException(404, "Notification not found")
    if item.read_at is None:
        session.execute(
            update(Notification).filter_by(**scope, read_at=None).values(read_at=datetime.now(UTC))
        )
        session.refresh(item)
    return item
