import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_database_integration import seed_repository
from test_github_integration import ORIGIN, setup_org
from test_source_analysis import commit, git, write

from backend import main
from backend.database.models import GitHubDelivery, RiskPrediction
from backend.database.session import organization_session
from backend.github.automation.worker import work_once
from backend.prediction.runtime import load_model

SECRET = "test-only-webhook-secret"
REPO = 830137


def send(api, event, payload, *, delivery=None, signed=True):
    body = json.dumps(payload).encode()
    digest = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest() if signed else "0" * 64
    return api.post(
        "/api/v1/github/webhook",
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=" + digest,
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": str(delivery or uuid4()),
        },
    )


@pytest.mark.postgres
def test_signed_event_to_analysis_and_advisory_publication(monkeypatch, migrated, tmp_path):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("CODEPULSE_PUBLIC_URL", ORIGIN)
    monkeypatch.setenv("GITHUB_APP_ID", "123456")
    monkeypatch.setenv("CODEPULSE_GITHUB_COMMENT_REPOSITORIES", str(REPO))
    monkeypatch.setenv("CODEPULSE_GITHUB_TEST_BUDGET_MS", "32000")
    monkeypatch.delenv("CODEPULSE_MODEL_DIRECTORY", raising=False)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = tmp_path / "fixture.pem"
    key.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_FILE", str(key))
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q")
    git(source, "config", "core.autocrlf", "false")
    write(source / "worker.py", "def answer():\n    return 1\n")
    write(
        source / "tests/test_worker.py",
        "from worker import answer\n\ndef test_worker():\n    assert answer()\n",
    )
    base_sha = commit(source)
    write(source / "worker.py", "def answer():\n    return 2\n")
    head_sha = commit(source)
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    checks, comments = [], []
    root = "/repos/octo/repo"

    def run(identifier, sha, concluded, conclusion):
        return {
            "id": identifier,
            "head_sha": sha,
            "status": "completed",
            "run_attempt": 1,
            "conclusion": conclusion,
            "run_started_at": past,
            "updated_at": concluded,
        }

    def github(request):
        path = request.url.path
        token = request.headers["Authorization"].removeprefix("Bearer ")
        if path == f"/app/installations/{REPO}/access_tokens":
            claims = jwt.decode(token, private.public_key(), algorithms=["RS256"])
            assert claims["iss"] == "123456"
            scope = json.loads(request.content)
            assert scope["repository_ids"] == [REPO]
            permissions = scope["permissions"]
            if permissions == {"checks": "write"}:
                name = "checks"
            elif permissions == {"pull_requests": "write"}:
                name = "comments"
            else:
                assert permissions == {"contents": "read", "actions": "read"}
                name = "read"
            return httpx.Response(201, json={"token": name})
        if path == f"/repositories/{REPO}":
            assert token == "read"
            return httpx.Response(200, json={"id": REPO, "full_name": "octo/repo"})
        if path == root + "/commits/" + head_sha:
            assert token == "read"
            revision = {"date": past, "name": "Fixture"}
            return httpx.Response(
                200,
                json={
                    "sha": head_sha,
                    "commit": {
                        "message": "Fixture",
                        "author": revision,
                        "committer": revision,
                    },
                },
            )
        if path == root + "/actions/runs":
            assert token == "read"
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        run(1, base_sha, past, "failure"),
                        run(2, head_sha, past, "success"),
                        run(3, "a" * 40, future, "success"),
                    ]
                },
            )
        if path == root + "/check-runs":
            assert request.method == "POST" and token == "checks"
            payload = json.loads(request.content)
            assert payload["head_sha"] == head_sha
            assert payload["conclusion"] == "neutral"
            assert payload["details_url"].startswith(ORIGIN + "/automation?")
            assert payload["details_url"] in payload["output"]["summary"]
            checks.append(payload)
            if len(checks) == 1:
                return httpx.Response(429, headers={"Retry-After": "60"})
            if len(checks) == 3:
                return httpx.Response(502)
            return httpx.Response(201, json={"id": 456})
        if path == root + f"/commits/{head_sha}/check-runs":
            assert request.method == "GET" and token == "checks"
            return httpx.Response(
                200,
                json={
                    "check_runs": [
                        {
                            "id": 458,
                            "external_id": checks[-1]["external_id"],
                            "app": {"id": 123456},
                        },
                    ]
                },
            )
        if path == root + "/issues/7/comments":
            assert request.method == "POST" and token == "comments"
            comments.append(json.loads(request.content)["body"])
            return httpx.Response(201, json={"id": 457})
        raise AssertionError(f"Unexpected GitHub request {request.method} {path}")

    monkeypatch.setattr(
        "backend.github.automation.worker.make_http",
        lambda: httpx.Client(transport=httpx.MockTransport(github)),
    )
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "automation-" + uuid4().hex)
        _, outsider = setup_org(api, "outsider-" + uuid4().hex)
        with organization_session(migrated, UUID(org), None) as session:
            repo = str(seed_repository(session, REPO).id)
        monkeypatch.setenv("GITHUB_APP_INSTALLATIONS", json.dumps({org: [REPO]}))
        monkeypatch.setenv(
            "CODEPULSE_ANALYSIS_REPOSITORIES", json.dumps({f"{org}/{repo}": str(source)})
        )
        endpoint = f"/api/v1/organizations/{org}/repositories/{repo}/github-automation"
        common = {"installation": {"id": REPO}, "repository": {"id": REPO}}
        push = common | {"ref": "refs/heads/main", "before": base_sha, "after": head_sha}
        assert send(api, "push", push, signed=False).status_code == 401
        assert send(api, "push", push | {"installation": {"id": 12}}).status_code == 202
        assert api.get(endpoint, headers=actor).json() == []
        delivery = uuid4()
        assert send(api, "push", push, delivery=delivery).status_code == 202
        assert send(api, "push", push, delivery=delivery).status_code == 202
        assert send(api, "push", push).status_code == 202
        [pending] = api.get(endpoint, headers=actor).json()
        assert pending["status"] == "queued"
        detail = f"{endpoint}/{pending['id']}"
        assert api.get(detail).status_code == 401
        assert api.get(detail, headers=outsider).status_code == 403

        def expedite(id):
            with migrated.begin() as connection:
                connection.execute(
                    update(GitHubDelivery)
                    .where(GitHubDelivery.id == UUID(id))
                    .values(available_at=datetime.now(UTC) - timedelta(seconds=1))
                )

        assert work_once(migrated)
        throttled = api.get(detail, headers=actor).json()
        assert throttled["status"] == "queued", throttled
        assert throttled["error_code"] == "rate_limited"
        assert datetime.fromisoformat(throttled["available_at"]) > datetime.now(UTC) + timedelta(
            seconds=50
        )
        assert not work_once(migrated)
        expedite(pending["id"])
        assert work_once(migrated)
        report = api.get(detail, headers=actor).json()
        assert report["status"] == "succeeded"
        assert report["publication"]["check_id"] == 456
        assert report["result"] == throttled["result"]
        assert checks[0]["external_id"] == checks[1]["external_id"] == pending["id"]
        assert comments == []
        result = report["result"]
        assert result["source"]["summary"]["changed_files"] == 1
        assert result["dependency_impact"]["head"]["changed"] == ["worker"]
        assert any(
            row["module"].endswith("test_worker")
            for row in result["dependency_impact"]["head"]["affected"]
        )
        selection = result["test_recommendations"]
        assert selection["selected"]
        assert selection["estimated_selected_ms"] <= selection["budget_ms"] == 32000
        prediction = result["prediction"]
        assert prediction["status"] == "ok"
        assert prediction["model_version"] == load_model().metadata["model_version"]
        explanation = prediction["explanation"]
        assert explanation["method"] == "tree_shap"
        assert explanation["history"]["build_count"] == 1
        assert explanation["history"]["failure_count"] == 1
        with organization_session(migrated, UUID(org), None) as session:
            persisted = session.scalar(select(RiskPrediction))
            assert str(persisted.id) == prediction["prediction_id"]
            assert persisted.commit_sha == head_sha

        pull = common | {
            "action": "opened",
            "number": 7,
            "pull_request": {
                "head": {"sha": head_sha, "repo": common["repository"]},
                "base": {"sha": base_sha, "repo": common["repository"]},
            },
        }
        fork = pull | {
            "pull_request": pull["pull_request"]
            | {
                "head": {"sha": head_sha, "repo": {"id": 999}},
            }
        }
        assert send(api, "pull_request", fork).status_code == 202
        assert not work_once(migrated)
        assert send(api, "pull_request", pull).status_code == 202
        assert work_once(migrated)
        pr = next(row for row in api.get(endpoint, headers=actor).json() if row["pull_number"])
        assert pr["error_code"] == "temporary_upstream"
        expedite(pr["id"])
        assert work_once(migrated)
        pr = api.get(f"{endpoint}/{pr['id']}", headers=actor).json()
        assert pr["status"] == "succeeded", pr
        assert pr["publication"]["check_id"] == 458
        assert pr["publication"]["comment_id"] == 457
        assert len(checks) == 3
        assert len(comments) == 1 and checks[-1]["details_url"] in comments[0]
        assert not work_once(migrated)

        assert send(api, "push", push | {"ref": "refs/heads/after-revocation"}).status_code == 202
        monkeypatch.setenv("GITHUB_APP_INSTALLATIONS", "{}")
        assert work_once(migrated)
        assert any(
            row["error_code"] == "installation_not_authorized"
            for row in api.get(endpoint, headers=actor).json()
        )
        assert len(checks) == 3
