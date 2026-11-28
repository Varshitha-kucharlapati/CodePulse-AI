import logging

from alembic import context
from sqlalchemy import text

from backend.auth import models as auth_models
from backend.database.session import database_url, make_engine

target_metadata = auth_models.Base.metadata


def run_online():
    existing = context.config.attributes.get("connection")
    if existing is not None:
        migrate(existing)
        return

    logging.basicConfig(level=logging.INFO)
    engine = make_engine()
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()


def migrate(connection):
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_server_default=True
    )
    with context.begin_transaction():
        connection.execute(text("SELECT pg_advisory_xact_lock(9220221699873566)"))
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    run_online()
