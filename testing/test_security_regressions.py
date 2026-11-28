import io
import json
import logging
import os
import shutil
import stat
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

import pytest
from fastapi.testclient import TestClient
from test_source_analysis import commit, git, write

from backend import main
from backend.__main__ import trusted_proxies
from backend.analysis.git import Git
from backend.auth.core import Settings
from backend.github.artifacts import junit_tests
from backend.github.client import GitHubError
from backend.prediction.runtime import DEFAULT_PATH, digest, load_model
from backend.security import sandbox
from backend.security.http import MAX_BODY

ORIGIN = "http://localhost:5173"


def test_untrusted_archive_members_and_git_child_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fixture")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "99")
    assert "GITHUB_WEBHOOK_SECRET" not in Git(tmp_path).env
    assert "GIT_CONFIG_COUNT" not in Git(tmp_path).env
    unsafe_entries = [ZipInfo("../case.xml"), ZipInfo("report.xml")]
    unsafe_entries[1].create_system = 3
    unsafe_entries[1].external_attr = stat.S_IFLNK << 16
    for entry in unsafe_entries:
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr(entry, "<testsuite />")
        with pytest.raises(GitHubError, match="unsafe_test_artifact_member"):
            junit_tests(data.getvalue())


def test_trust_boundaries_for_forwarding_and_model_overrides(monkeypatch, tmp_path):
    assert trusted_proxies("127.0.0.1, 10.2.0.0/24") == "127.0.0.1,10.2.0.0/24"
    for entry in ("*", "0.0.0.0/0", "::/0"):
        with pytest.raises(ValueError):
            trusted_proxies(entry)
    artifact = tmp_path / "model"
    shutil.copytree(DEFAULT_PATH, artifact)
    manifest = artifact / "metadata.json"
    monkeypatch.setenv("CODEPULSE_MODEL_DIRECTORY", str(artifact))
    monkeypatch.delenv("CODEPULSE_MODEL_METADATA_SHA256", raising=False)
    with pytest.raises(ValueError, match="trusted metadata checksum"):
        load_model()
    monkeypatch.setenv("CODEPULSE_MODEL_METADATA_SHA256", digest(manifest))
    assert load_model().metadata["family"] == "xgboost"
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    metadata["family"] = "logistic"
    obsolete = artifact / "model.joblib"
    obsolete.write_bytes(b"legacy-format-fixture")
    metadata["sha256"]["model.joblib"] = digest(obsolete)
    manifest.write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setenv("CODEPULSE_MODEL_METADATA_SHA256", digest(manifest))
    with pytest.raises(ValueError, match="Invalid model artifact file"):
        load_model()


def test_production_rejects_local_transport_and_development_database_secret(monkeypatch):
    monkeypatch.setenv("CODEPULSE_ENV", "production")
    monkeypatch.setenv("POSTGRES_PASSWORD", "codepulse_dev")
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", "https://codepulse.example")
    with pytest.raises(ValueError, match="deployment-supplied"):
        Settings.load()
    monkeypatch.setenv("POSTGRES_PASSWORD", "fixture-deployment-secret")
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with pytest.raises(ValueError, match="requires HTTPS"):
        Settings.load()
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", "https://codepulse.example")
    assert Settings.load().secure_cookies


def test_container_configuration_and_fail_closed_without_a_runner(monkeypatch):
    args = sandbox.sandbox_command("codepulse-test-fixture", "run", ["tests/test_example.py"])
    for flag in (
        "--network=none",
        "--read-only",
        "--user=65532:65532",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges=true",
        "--memory=384m",
        "--cpus=1",
        "--pids-limit=64",
    ):
        assert flag in args
    assert "--mount" not in args and "--env" not in args and "-v" not in args
    with pytest.raises(sandbox.SandboxError, match="relative pytest"):
        sandbox.sandbox_command("codepulse-test-fixture", "run", ["../tests/test_example.py"])

    def unavailable(*_):
        raise FileNotFoundError

    monkeypatch.setattr(sandbox, "exchange", unavailable)
    with pytest.raises(sandbox.SandboxError, match="local Docker runner"):
        sandbox.pytest_in_container(b"", "run", ["tests"])


@pytest.mark.skipif(
    os.getenv("CODEPULSE_TEST_SANDBOX") != "1", reason="Requires local Docker image"
)
def test_real_sandbox_runs_committed_tests_without_host_access(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEPULSE_TEST_HOST_MARKER", "fixture")
    git(tmp_path, "init", "-q")
    write(
        tmp_path / "test_boundary.py",
        """
import os
import socket
from pathlib import Path

def test_isolation():
    assert os.getuid() != 0
    assert "CODEPULSE_TEST_HOST_MARKER" not in os.environ
    assert not Path("/var/run/docker.sock").exists()
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
""".lstrip(),
    )
    commit(tmp_path)
    _, _, archive = sandbox.committed_snapshot(tmp_path)
    result = sandbox.pytest_in_container(archive, "run", ["test_boundary.py"])
    assert result.status == 0
    assert b"<testcase" in result.output
    assert result.python.startswith("3.12.")
    assert result.pytest == "9.0.3"


def test_streamed_body_limit_and_safe_request_logging():
    api = TestClient(main.app, base_url=ORIGIN)
    response = api.post(
        "/api/v1/auth/register", content=(b"x" * 1024 for _ in range(MAX_BODY // 1024 + 1))
    )
    assert response.status_code == 413, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    logger = logging.getLogger("codepulse.api")
    capture = Capture()
    previous = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(capture)
    try:
        api.get("/api/v1/unmatched-sensitive-path?marker=private-fixture")
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous)
    assert records[-1].path == "<unmatched>"
    assert "private-fixture" not in str(records[-1].__dict__)


@pytest.mark.postgres
def test_logout_with_missing_cookie_revokes_bearer_and_cross_origin_has_no_cors(
    monkeypatch, migrated
):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        registration = api.post(
            "/api/v1/auth/register",
            json={
                "email": f"{uuid4().hex}@example.com",
                "display_name": "Security fixture",
                "password": "fixture-password-only",
            },
        )
        assert registration.status_code == 201
        bearer = {"Authorization": f"Bearer {registration.json()['access_token']}"}
        assert api.get("/api/v1/users/me", headers=bearer).status_code == 200
        rejected = api.post(
            "/api/v1/auth/logout", headers=bearer | {"Origin": "https://other.test"}
        )
        assert rejected.status_code == 403
        assert "Access-Control-Allow-Origin" not in rejected.headers
        assert api.get("/api/v1/users/me", headers=bearer).status_code == 200
        api.cookies.clear()
        assert api.post("/api/v1/auth/logout", headers=bearer).status_code == 204
        assert api.get("/api/v1/users/me", headers=bearer).status_code == 401
