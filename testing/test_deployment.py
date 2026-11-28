import os
from time import time
from uuid import uuid4

import pytest
from psycopg import sql
from sqlalchemy import text

from backend.config import secret
from backend.database.bootstrap import provision
from backend.database.session import make_engine
from backend.jobs import health as worker_health
from backend.jobs.health import healthy, mark


def test_secret_file_and_ambiguous_configuration(monkeypatch, tmp_path):
    filename = tmp_path / "secret"
    filename.write_bytes(b"fixture-with-significant-space \r\n")
    monkeypatch.setenv("TEST_SECRET_FILE", str(filename))
    assert secret("TEST_SECRET") == "fixture-with-significant-space "
    monkeypatch.setenv("TEST_SECRET", "competing-value")
    with pytest.raises(ValueError, match="Set only one"):
        secret("TEST_SECRET")
    monkeypatch.delenv("TEST_SECRET")
    filename.unlink()
    with pytest.raises(ValueError, match="Cannot read TEST_SECRET_FILE"):
        secret("TEST_SECRET")


def test_worker_health_requires_a_recent_successful_poll(tmp_path):
    path = tmp_path / "heartbeat"
    assert not healthy(path, 60)
    mark(path)
    assert healthy(path, 60)
    os.utime(path, (time() - 61, time() - 61))
    assert not healthy(path, 60)


def test_worker_health_tolerates_timestamp_rounding_but_rejects_large_skew(monkeypatch, tmp_path):
    path = tmp_path / "heartbeat"
    mark(path)
    saved = path.stat().st_mtime
    monkeypatch.setattr(worker_health, "time", lambda: saved - 0.5)
    assert healthy(path, 60)
    monkeypatch.setattr(worker_health, "time", lambda: saved - 2)
    assert not healthy(path, 60)


@pytest.mark.postgres
def test_bootstrap_provisions_idempotent_non_inheriting_runtime_login(migrated):
    login = "codepulse_test_" + uuid4().hex[:16]
    password = "A test password with special ' characters"
    try:
        provision(migrated, login, password)
        provision(migrated, login, password)
        app = make_engine(migrated.url.set(username=login, password=password))
        try:
            with app.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT rolsuper, rolinherit, rolbypassrls FROM pg_roles "
                        "WHERE rolname = current_user"
                    )
                ).one()
                assert tuple(row) == (False, False, False)
                assert not connection.scalar(
                    text("SELECT has_table_privilege(current_user, 'users', 'SELECT')")
                )
                connection.execute(text("SET LOCAL ROLE codepulse_auth"))
                assert connection.scalar(
                    text("SELECT has_table_privilege(current_user, 'users', 'SELECT')")
                )
        finally:
            app.dispose()
    finally:
        with migrated.begin() as connection:
            connection.connection.driver_connection.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(login))
            )
