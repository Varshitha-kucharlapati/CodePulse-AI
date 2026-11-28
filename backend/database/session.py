import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from sqlalchemy import URL, Connection, Engine, create_engine, select, text
from sqlalchemy.orm import Session

from backend.config import secret
from backend.database.models import OrganizationMembership


def database_url() -> URL:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    return URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "codepulse"),
        password=secret("POSTGRES_PASSWORD", "codepulse_dev"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "55432")),
        database=os.getenv("POSTGRES_DB", "codepulse"),
    )


def make_engine(url: URL | str | None = None) -> Engine:
    return create_engine(
        url or database_url(), pool_pre_ping=True, connect_args={"connect_timeout": 3}
    )


@contextmanager
def organization_session(
    engine: Engine | Connection, organization_id: UUID, actor_id: UUID | None
) -> Iterator[Session]:
    """Open a transaction for an authenticated user or a trusted internal job."""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("SET LOCAL ROLE codepulse_runtime"))
        session.execute(
            text(
                "SELECT set_config('codepulse.organization_id', :organization_id, true), "
                "set_config('codepulse.actor_id', :actor_id, true), "
                "set_config('codepulse.can_write', 'false', true)"
            ),
            {"organization_id": str(organization_id), "actor_id": str(actor_id or "")},
        )
        role = None
        if actor_id is None:
            can_write = True
        else:
            role = session.scalar(
                select(OrganizationMembership.role).where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.user_id == actor_id,
                    OrganizationMembership.revoked_at.is_(None),
                )
            )
            if role is None:
                raise PermissionError("Active organization membership is required")
            can_write = role != "viewer"
        if can_write:
            session.execute(text("SELECT set_config('codepulse.can_write', 'true', true)"))
        session.info.update(organization_id=organization_id, actor_id=actor_id, role=role)
        yield session
