from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from backend.database.models import BackgroundJob

ACTIVE = ("queued", "running")


def enqueue(session, kind, key, payload, repository=None):
    organization = session.info["organization_id"]
    # Only submissions with this key serialize. The unique partial index is the final guard.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 133))"),
        {"key": f"{organization}:{key}"},
    )
    existing = session.scalar(
        select(BackgroundJob).where(
            BackgroundJob.organization_id == organization,
            BackgroundJob.dedupe_key == key,
            BackgroundJob.status.in_(ACTIVE),
        )
    )
    if existing:
        return existing
    return session.scalars(
        insert(BackgroundJob)
        .values(
            organization_id=organization,
            requested_by=session.info["actor_id"],
            repository_id=repository,
            kind=kind,
            dedupe_key=key,
            payload=payload,
        )
        .returning(BackgroundJob)
    ).one()


def claim(connection):
    with connection.begin():
        connection.execute(text("SET LOCAL ROLE codepulse_job_worker"))
        jobs = BackgroundJob.__table__
        # Every runner locks the same key for the entire unit of work. An orphaned running
        # row becomes terminal rather than replaying potentially completed external work.
        query = select(jobs).where(jobs.c.status.in_(ACTIVE))
        queued_ids = connection.execute(
            select(jobs.c.id)
            .where(jobs.c.status.in_(ACTIVE))
            .order_by(jobs.c.created_at, jobs.c.id)
        ).scalars()
        job = None
        for job_id in queued_ids:
            params = {"id": str(job_id)}
            if not connection.scalar(
                text("SELECT pg_try_advisory_lock(hashtextextended(:id, 134))"), params
            ):
                continue
            job = (
                connection.execute(
                    query.where(jobs.c.id == job_id).with_for_update(skip_locked=True)
                )
                .mappings()
                .first()
            )
            if job is not None:
                break
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:id, 134))"), params
            )
        if job is None:
            return None
        try:
            if job["status"] == "queued":
                connection.execute(
                    jobs.update()
                    .where(jobs.c.id == job["id"])
                    .values(
                        status="running",
                        started_at=datetime.now(UTC),
                    )
                )
        except BaseException:
            connection.invalidate()
            raise
        return dict(job)


def finish(connection, job, *, result=None, error=None):
    with connection.begin():
        connection.execute(text("SET LOCAL ROLE codepulse_job_worker"))
        table = BackgroundJob.__table__
        connection.execute(
            table.update()
            .where(table.c.id == job["id"])
            .values(
                status="failed" if error else "succeeded",
                result=result,
                error_code=error,
                finished_at=datetime.now(UTC),
            )
        )


def unlock(connection, job):
    try:
        with connection.begin():
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:id, 134))"),
                {"id": str(job["id"])},
            )
    except BaseException:
        connection.invalidate()
        raise
