import json
import os
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.analysis.engine import VERSION, compare
from backend.analysis.git import AnalysisError
from backend.auth.organizations import normalized_role
from backend.database.models import Repository, SourceAnalysis
from backend.database.services import AuditService
from backend.database.session import organization_session


def repository_path(organization, repository):
    try:
        mapping = json.loads(os.getenv("CODEPULSE_ANALYSIS_REPOSITORIES") or "{}")
        path = Path(mapping[f"{organization}/{repository}"])
        if not path.is_absolute():
            raise ValueError
        return path
    except KeyError:
        raise AnalysisError("source_not_configured") from None
    except (TypeError, ValueError):
        raise AnalysisError("source_configuration_invalid") from None


def require_repository(session, organization, repository):
    if (
        session.scalar(
            select(Repository.id).where(
                Repository.organization_id == organization,
                Repository.id == repository,
            )
        )
        is None
    ):
        raise AnalysisError("repository_not_found")


def require_writer(session):
    if normalized_role(session.info["role"]) not in {
        "administrator",
        "developer",
        "engineering_manager",
    }:
        raise PermissionError


def find(session, organization, repository, base, head):
    return session.scalar(
        select(SourceAnalysis).filter_by(
            organization_id=organization,
            repository_id=repository,
            base_sha=base,
            head_sha=head,
            engine_version=VERSION,
        )
    )


def as_result(row):
    return {"id": row.id, "created_at": row.created_at, **row.result}


def get_comparison(engine, organization, actor, repository, base, head):
    with organization_session(engine, organization, actor) as session:
        require_repository(session, organization, repository)
        row = find(session, organization, repository, base, head)
        if row is None:
            raise AnalysisError("analysis_not_found")
        return as_result(row)


def analyze_comparison(engine, organization, actor, repository, base, head):
    with organization_session(engine, organization, actor) as session:
        require_repository(session, organization, repository)
        require_writer(session)
        row = find(session, organization, repository, base, head)
        if row and row.result["status"] == "complete":
            return as_result(row)

    result = compare(repository_path(organization, repository), base, head)
    with organization_session(engine, organization, actor) as session:
        require_repository(session, organization, repository)
        require_writer(session)
        statement = insert(SourceAnalysis).values(
            organization_id=organization,
            repository_id=repository,
            base_sha=base,
            head_sha=head,
            engine_version=VERSION,
            result=result,
        )
        saved = session.scalar(
            statement.on_conflict_do_update(
                index_elements=[
                    "organization_id",
                    "repository_id",
                    "base_sha",
                    "head_sha",
                    "engine_version",
                ],
                set_={"result": statement.excluded.result},
                where=SourceAnalysis.result["status"].astext == "partial",
            ).returning(SourceAnalysis)
        )
        if saved:
            AuditService(session).record(
                "analysis.completed",
                "repository",
                repository,
                details={
                    "base_sha": base,
                    "head_sha": head,
                    "status": result["status"],
                },
            )
        return as_result(saved or find(session, organization, repository, base, head))
