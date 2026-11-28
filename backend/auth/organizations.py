from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from backend.api.contracts import MemberResponse, OrganizationResponse, RepositoryResponse
from backend.auth.core import audit, auth_session, now, rate_limit
from backend.auth.models import AuthEvent
from backend.auth.routes import Actor, DisplayName
from backend.database.models import (
    Organization,
    OrganizationMembership,
    Repository,
    RiskPrediction,
    TestExecution,
    User,
)
from backend.database.repositories import OrganizationRepository
from backend.database.session import organization_session

router = APIRouter(prefix="/organizations", tags=["organizations"])
Role = Literal["developer", "qa_engineer", "engineering_manager", "administrator"]
ADMIN_ROLES = ("owner", "admin", "administrator")
TEST_EXECUTION_ROLES = {"qa_engineer", "engineering_manager", "administrator"}
LEGACY_ROLES = {"owner": "administrator", "admin": "administrator", "member": "developer"}


class OrganizationInput(BaseModel):
    name: DisplayName
    slug: Annotated[
        str, StringConstraints(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    ]


Limit = Annotated[int, Query(ge=1, le=100)]
PAGINATION = {
    200: {
        "headers": {
            "X-Next-Cursor": {
                "schema": {"type": "string", "format": "uuid"},
                "description": "Pass as after to request the next page.",
            }
        }
    },
}


class ActivityPrediction(BaseModel):
    id: UUID
    risk_score: float
    commit_sha: str
    model_version_id: UUID


class ActivityTest(BaseModel):
    id: UUID
    test_case_id: UUID
    outcome: str


class AuditEvent(BaseModel):
    event: str
    user_id: UUID | None
    subject_id: UUID | None
    occurred_at: datetime


def bounded(rows, limit, response, cursor):
    rows = list(rows)
    if len(rows) > limit:
        response.headers["X-Next-Cursor"] = str(cursor(rows[limit - 1]))
    return rows[:limit]


class MembershipInput(BaseModel):
    role: Role


def normalized_role(role: str) -> str:
    return LEGACY_ROLES.get(role, role)


def active_memberships():
    return select(OrganizationMembership).where(OrganizationMembership.revoked_at.is_(None))


def require_admin(session, organization_id: UUID, user_id: UUID):
    membership = session.scalar(
        active_memberships().where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
        )
    )
    if membership is None or membership.role not in ADMIN_ROLES:
        raise HTTPException(403, "Administrator permission required")


@router.get("", response_model=list[OrganizationResponse], responses=PAGINATION)
def list_organizations(
    request: Request,
    actor: Actor,
    response: Response,
    limit: Limit = 100,
    after: UUID | None = None,
):
    with auth_session(request.app.state.auth_engine) as session:
        rows = session.execute(
            select(Organization, OrganizationMembership.role)
            .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
            .where(
                OrganizationMembership.user_id == actor.user_id,
                OrganizationMembership.revoked_at.is_(None),
                Organization.id > after if after else True,
            )
            .order_by(Organization.id)
            .limit(limit + 1)
        )
        return [
            {"id": org.id, "name": org.name, "slug": org.slug, "role": normalized_role(role)}
            for org, role in bounded(rows, limit, response, lambda row: row[0].id)
        ]


@router.post("", status_code=201, response_model=OrganizationResponse)
def create_organization(payload: OrganizationInput, request: Request, actor: Actor):
    rate_limit(request, "create_org", 30, identity=str(actor.user_id))
    try:
        with auth_session(request.app.state.auth_engine) as session:
            org = Organization(slug=payload.slug, name=payload.name)
            session.add(org)
            session.flush()
            session.add(
                OrganizationMembership(
                    organization_id=org.id,
                    user_id=actor.user_id,
                    role="administrator",
                )
            )
            audit(session, "organization.created", actor.user_id, org.id)
    except IntegrityError as exc:
        raise HTTPException(409, "Organization could not be created") from exc
    return {"id": org.id, "name": org.name, "slug": org.slug, "role": "administrator"}


@router.get("/{organization_id}/members", response_model=list[MemberResponse], responses=PAGINATION)
def members(
    organization_id: UUID,
    request: Request,
    actor: Actor,
    response: Response,
    limit: Limit = 100,
    after: UUID | None = None,
):
    with auth_session(request.app.state.auth_engine) as session:
        require_admin(session, organization_id, actor.user_id)
        rows = session.execute(
            select(OrganizationMembership, User.display_name)
            .join(User, User.id == OrganizationMembership.user_id)
            .where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.revoked_at.is_(None),
                OrganizationMembership.user_id > after if after else True,
            )
            .order_by(OrganizationMembership.user_id)
            .limit(limit + 1)
        )
        return [
            {"user_id": member.user_id, "display_name": name, "role": normalized_role(member.role)}
            for member, name in bounded(rows, limit, response, lambda row: row[0].user_id)
        ]


def change_membership(
    request: Request, actor: Actor, organization_id: UUID, user_id: UUID, role: Role | None
):
    rate_limit(request, "membership", 90, identity=str(actor.user_id))
    with auth_session(request.app.state.auth_engine) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:org, 417))"),
            {"org": str(organization_id)},
        )
        require_admin(session, organization_id, actor.user_id)
        target = session.scalar(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == user_id,
            )
        )
        if (
            target
            and target.revoked_at is None
            and target.role in ADMIN_ROLES
            and role != "administrator"
        ):
            count = session.scalar(
                select(func.count())
                .select_from(OrganizationMembership)
                .where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.revoked_at.is_(None),
                    OrganizationMembership.role.in_(ADMIN_ROLES),
                )
            )
            if count == 1:
                raise HTTPException(409, "The organization must retain an administrator")
        if role is None:
            if target is None or target.revoked_at is not None:
                raise HTTPException(404, "Membership not found")
            target.revoked_at = now()
            action = "membership.revoked"
        else:
            if target is None:
                if session.get(User, user_id) is None:
                    raise HTTPException(404, "User not found")
                target = OrganizationMembership(
                    organization_id=organization_id, user_id=user_id, role=role
                )
                session.add(target)
            target.role = role
            target.revoked_at = None
            action = f"membership.role.{role}"
        audit(session, action, actor.user_id, organization_id, user_id)


@router.put("/{organization_id}/members/{user_id}", status_code=204)
def put_member(
    organization_id: UUID, user_id: UUID, payload: MembershipInput, request: Request, actor: Actor
):
    change_membership(request, actor, organization_id, user_id, payload.role)


@router.delete("/{organization_id}/members/{user_id}", status_code=204)
def revoke_member(organization_id: UUID, user_id: UUID, request: Request, actor: Actor):
    change_membership(request, actor, organization_id, user_id, None)


def repository_result(record: Repository):
    return {
        "id": record.id,
        "owner": record.owner,
        "name": record.name,
        "default_branch": record.default_branch,
        "github": record.github_metadata,
        "sync": (record.github_sync or {}).get("report"),
    }


@router.get(
    "/{organization_id}/repositories", response_model=list[RepositoryResponse], responses=PAGINATION
)
def repositories(
    organization_id: UUID,
    request: Request,
    actor: Actor,
    response: Response,
    after: UUID | None = None,
    limit: Limit = 100,
):
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            return [
                repository_result(row)
                for row in bounded(
                    OrganizationRepository(session, Repository).list(after=after, limit=limit + 1),
                    limit,
                    response,
                    lambda row: row.id,
                )
            ]
    except PermissionError as exc:
        raise HTTPException(403, "Organization membership required") from exc


@router.get("/{organization_id}/repositories/{repository_id}", response_model=RepositoryResponse)
def repository(organization_id: UUID, repository_id: UUID, request: Request, actor: Actor):
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            row = OrganizationRepository(session, Repository).get(repository_id)
            if row is None:
                raise HTTPException(404, "Repository not found")
            return repository_result(row)
    except PermissionError as exc:
        raise HTTPException(403, "Organization membership required") from exc


def repository_activity(
    request: Request, actor: Actor, organization_id: UUID, repository_id: UUID, model, roles
):
    try:
        with organization_session(
            request.app.state.auth_engine, organization_id, actor.user_id
        ) as session:
            if normalized_role(session.info["role"]) not in roles:
                raise HTTPException(403, "Role does not permit access to this resource")
            if OrganizationRepository(session, Repository).get(repository_id) is None:
                raise HTTPException(404, "Repository not found")
            rows = list(
                session.scalars(
                    select(model)
                    .where(
                        model.organization_id == organization_id,
                        model.repository_id == repository_id,
                    )
                    .order_by(model.created_at.desc(), model.id.desc())
                    .limit(100)
                )
            )
            if model is RiskPrediction:
                return [
                    {
                        "id": row.id,
                        "risk_score": row.risk_score,
                        "commit_sha": row.commit_sha,
                        "model_version_id": row.model_version_id,
                    }
                    for row in rows
                ]
            return [
                {"id": row.id, "test_case_id": row.test_case_id, "outcome": row.outcome}
                for row in rows
            ]
    except PermissionError as exc:
        raise HTTPException(403, "Organization membership required") from exc


@router.get(
    "/{organization_id}/repositories/{repository_id}/test-executions",
    response_model=list[ActivityTest],
)
def test_executions(organization_id: UUID, repository_id: UUID, request: Request, actor: Actor):
    return repository_activity(
        request,
        actor,
        organization_id,
        repository_id,
        TestExecution,
        TEST_EXECUTION_ROLES,
    )


@router.get(
    "/{organization_id}/repositories/{repository_id}/risk-predictions",
    response_model=list[ActivityPrediction],
)
def risk_predictions(organization_id: UUID, repository_id: UUID, request: Request, actor: Actor):
    return repository_activity(
        request,
        actor,
        organization_id,
        repository_id,
        RiskPrediction,
        {"developer", "engineering_manager", "administrator"},
    )


@router.get("/{organization_id}/audit-events", response_model=list[AuditEvent])
def organization_audit(organization_id: UUID, request: Request, actor: Actor):
    with auth_session(request.app.state.auth_engine) as session:
        membership = session.scalar(
            active_memberships().where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == actor.user_id,
            )
        )
        if membership is None or normalized_role(membership.role) not in {
            "administrator",
            "engineering_manager",
        }:
            raise HTTPException(403, "Role does not permit audit access")
        events = session.scalars(
            select(AuthEvent)
            .where(AuthEvent.organization_id == organization_id)
            .order_by(AuthEvent.occurred_at.desc(), AuthEvent.id.desc())
            .limit(100)
        )
        return [
            {
                "event": row.event,
                "user_id": row.user_id,
                "subject_id": row.subject_id,
                "occurred_at": row.occurred_at,
            }
            for row in events
        ]
