import json
import socket
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_database_integration import seed_repository
from test_github_integration import setup_org
from test_source_analysis import git

from backend import main
from backend.database.models import Repository
from backend.database.session import database_url, make_engine, organization_session

ORIGIN = "http://localhost:5173"
VALID_SHA = "a" * 40


@pytest.mark.postgres
def test_empty_repository_lists_and_source_analysis_failures(monkeypatch, migrated, tmp_path):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    empty_git = tmp_path / "empty"
    empty_git.mkdir()
    git(empty_git, "init", "-q")
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "empty-" + uuid4().hex)
        with organization_session(migrated, UUID(org), None) as session:
            repo = seed_repository(session, uuid4().int % (2**62) + 1)
        root = f"/api/v1/organizations/{org}/repositories/{repo.id}"
        for resource in ("commits", "pull-requests", "builds", "predictions"):
            response = api.get(f"{root}/{resource}", headers=actor)
            assert response.status_code == 200, response.text
            assert response.json() == {"items": [], "next_cursor": None}
        assert api.get(root + "/commits/" + VALID_SHA, headers=actor).status_code == 404
        assert api.get(root + "/commits?limit=0", headers=actor).status_code == 422
        payload = {"base_sha": VALID_SHA, "head_sha": "b" * 40}
        for directory, status, code in (
            (tmp_path / "missing", 409, "source_unavailable"),
            (empty_git, 422, "git_object_unavailable"),
        ):
            monkeypatch.setenv(
                "CODEPULSE_ANALYSIS_REPOSITORIES",
                json.dumps({f"{org}/{repo.id}": str(directory)}),
            )
            response = api.post(root + "/analysis/dependency-graph", headers=actor, json=payload)
            assert response.status_code == status, response.text
            assert response.json()["error"]["code"] == code
        invalid = api.post(
            root + "/analysis/dependency-graph",
            headers=actor,
            json=payload | {"head_sha": "not-a-revision"},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "validation_error"


@pytest.mark.postgres
def test_startup_with_missing_model_keeps_api_ready_and_never_scores(
    monkeypatch, migrated, tmp_path
):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("CODEPULSE_MODEL_DIRECTORY", str(tmp_path / "absent"))
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "model-unavailable-" + uuid4().hex)
        with organization_session(migrated, UUID(org), None) as session:
            repo = seed_repository(session, uuid4().int % (2**62) + 1)
        root = f"/api/v1/organizations/{org}"
        assert api.get("/api/v1/health/ready").status_code == 200
        model = api.get(root + "/models/active", headers=actor)
        assert model.status_code == 503
        response = api.post(
            f"{root}/repositories/{repo.id}/predictions/ci-failure",
            headers=actor,
            json={"commit_sha": VALID_SHA},
        )
        assert response.status_code == 503
        assert response.json()["reason"] == "trained_model_not_loaded"
        assert "failure_probability" not in response.json()


def test_real_database_connection_failure_returns_safe_503(monkeypatch):
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    # Reserve a loopback port without listening so it cannot point at a real database.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        url = database_url().set(
            host="127.0.0.1", port=reserved.getsockname()[1], password="qa-private-marker"
        )
        monkeypatch.setattr(main, "make_engine", lambda: make_engine(url))
        with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
            assert api.get("/api/v1/health/live").status_code == 200
            response = api.get("/api/v1/health/ready")
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "database_unavailable"
            assert "qa-private-marker" not in response.text
            protected = api.get("/api/v1/users/me", headers={"Authorization": "Bearer " + "q" * 43})
            assert protected.status_code == 503
            assert protected.json()["error"]["code"] == "database_unavailable"


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("upstream", "expected", "code", "calls"),
    [
        (404, 404, "unavailable", 1),
        (429, 429, "rate_limited", 1),
        (503, 502, "temporary_upstream", 3),
    ],
)
def test_github_connection_failures_do_not_save_repository(
    monkeypatch, migrated, upstream, expected, code, calls
):
    from backend.github import service

    seen = []

    def respond(request):
        seen.append(request.url.path)
        return httpx.Response(upstream, headers={"Retry-After": "73"}, text="qa-private-upstream")

    # Keep the real HTTP client and retry policy, advancing retry delays without sleeping.
    factory = service.GitHubClient
    monkeypatch.setattr(
        service,
        "GitHubClient",
        lambda *args, **kwargs: factory(*args, sleep=lambda _: None, **kwargs),
    )
    monkeypatch.setattr(
        service, "make_http", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "github-error-" + uuid4().hex)
        path = f"/api/v1/organizations/{org}/github/repositories"
        invalid = api.post(path, headers=actor, json={"owner": "team", "name": ".."})
        assert invalid.status_code == 422 and not seen
        response = api.post(path, headers=actor, json={"owner": "team", "name": "repo"})
        assert response.status_code == expected, response.text
        assert response.json()["error"]["code"] == code
        assert "qa-private-upstream" not in response.text
        if upstream == 429:
            assert response.headers["Retry-After"] == "73"
        assert seen == ["/repos/team/repo"] * calls
        with organization_session(migrated, UUID(org), None) as session:
            assert session.scalar(select(func.count()).select_from(Repository)) == 0
