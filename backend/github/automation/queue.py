"""Persist automation claims and checkpoints independently of remote writes."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from backend.database.models import GitHubDelivery

table = GitHubDelivery.__table__
MAX_ATTEMPTS = 4
ROLE = text("SET LOCAL ROLE codepulse_automation")
LOCK = text("SELECT pg_try_advisory_lock(hashtextextended(:key, 611))")
UNLOCK = text("SELECT pg_advisory_unlock(hashtextextended(:key, 611))")


def claim(connection):
    with connection.begin():
        connection.execute(ROLE)
        active = (
            table.c.status.in_(("queued", "running")),
            table.c.available_at <= datetime.now(UTC),
        )
        ids = connection.scalars(
            select(table.c.id).where(*active).order_by(table.c.available_at, table.c.id).limit(64)
        ).all()
        for identity in ids:
            params = {"key": str(identity)}
            if not connection.scalar(LOCK, params):
                continue
            job = (
                connection.execute(
                    select(table)
                    .where(*active, table.c.id == identity)
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .first()
            )
            if job is None:
                connection.execute(UNLOCK, params)
                continue
            connection.execute(
                table.update()
                .where(table.c.id == identity)
                .values(status="running", attempts=job["attempts"] + 1)
            )
            return dict(job) | {"attempts": job["attempts"] + 1}
        return None


def update(connection, job, **values):
    with connection.begin():
        connection.execute(ROLE)
        connection.execute(table.update().where(table.c.id == job["id"]).values(**values))
    job.update(values)


def checkpoint(session, job, result):
    session.execute(ROLE)
    session.execute(table.update().where(table.c.id == job["id"]).values(result=result))


def release(connection, job):
    try:
        with connection.begin():
            connection.execute(UNLOCK, {"key": str(job["id"])})
    except BaseException:
        connection.invalidate()
        raise


def stop_or_retry(connection, job, error):
    transient = error.code in {
        "temporary_upstream",
        "rate_limited",
        "source_fetch_failed",
        "publication_unconfirmed",
    }
    if transient and job["attempts"] < MAX_ATTEMPTS:
        delay = max(error.retry_after or 0, 15 * 2 ** (job["attempts"] - 1))
        update(
            connection,
            job,
            status="queued",
            error_code=error.code,
            available_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
    else:
        update(connection, job, status="failed", error_code=error.code)
