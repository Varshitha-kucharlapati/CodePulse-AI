import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from backend.database.session import database_url, make_engine


@pytest.fixture(scope="module")
def database():
    if os.getenv("CODEPULSE_TEST_POSTGRES") != "1":
        pytest.skip("Set CODEPULSE_TEST_POSTGRES=1 to run PostgreSQL integration tests")
    name = f"codepulse_test_{uuid4().hex}"
    url = database_url()
    admin = make_engine(url.set(database="postgres"))
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            driver = connection.connection.driver_connection
            driver.execute(
                sql.SQL(
                    "CREATE DATABASE {} WITH TEMPLATE template0 ENCODING 'UTF8' "
                    "LC_COLLATE 'C' LC_CTYPE 'C'"
                ).format(sql.Identifier(name))
            )
        engine = make_engine(url.set(database=name))
        try:
            yield engine
        finally:
            engine.dispose()
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                driver = connection.connection.driver_connection
                driver.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
    finally:
        admin.dispose()


def migrate(engine, operation, *args):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        operation(config, *args)


@pytest.fixture(scope="module")
def migrated(database):
    migrate(database, command.upgrade, "head")
    return database
