"""Migrate the configured database and optionally provision a service login."""

import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from psycopg import sql

from backend.config import secret
from backend.database.session import make_engine
from backend.logging_config import configure_logging

ROLES = ("codepulse_auth", "codepulse_runtime", "codepulse_job_worker", "codepulse_automation")
ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger("codepulse.migrate")


def provision(engine, username, password):
    if len(password) < 24 or password == secret("POSTGRES_PASSWORD"):
        raise ValueError("Provide a distinct service database password of at least 24 characters")
    with engine.begin() as connection:
        driver = connection.connection.driver_connection
        driver.execute("SELECT pg_advisory_xact_lock(9220221699873566)")
        row = driver.execute(
            """
            SELECT rolcanlogin, rolsuper OR rolcreatedb OR rolcreaterole
                OR rolreplication OR rolbypassrls OR rolname = current_user
            FROM pg_roles WHERE rolname = %s
            """,
            (username,),
        ).fetchone()
        if row and (not row[0] or row[1]):
            raise ValueError("Refusing to change an existing privileged or group database role")
        action = sql.SQL("ALTER ROLE") if row else sql.SQL("CREATE ROLE")
        driver.execute(
            sql.SQL("{} {} LOGIN NOINHERIT PASSWORD {}").format(
                action, sql.Identifier(username), sql.Literal(password)
            )
        )
        driver.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                sql.SQL(", ").join(map(sql.Identifier, ROLES)), sql.Identifier(username)
            )
        )


def main():
    configure_logging(os.getenv("LOG_LEVEL", "INFO"))
    engine = None
    try:
        engine = make_engine()
        username = os.getenv("CODEPULSE_RUNTIME_DB_USER")
        password = secret("CODEPULSE_RUNTIME_DB_PASSWORD") if username else ""
        config = Config(str(ROOT / "alembic.ini"))
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        if username:
            provision(engine, username, password)
        logger.info("Database migration complete")
    except Exception as error:
        logger.error("Database bootstrap failed", extra={"error_type": type(error).__name__})
        raise SystemExit(1) from None
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    main()
