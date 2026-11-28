from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from test_database_integration import seed_repository

from backend import main
from backend.auth import github
from backend.auth.core import OAUTH_COOKIE, REFRESH_COOKIE, Settings, digest, now
from backend.auth.models import AuthEvent, PasswordCredential, SessionToken
from backend.database.models import Notification, OrganizationMembership
from backend.database.session import organization_session

pytestmark = pytest.mark.postgres
ORIGIN = "https://codepulse.example"
PASSWORD = "test-only-correct-password"


@pytest.fixture
def client(monkeypatch, migrated):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        yield client


def authorization(token):
    return {"Authorization": f"Bearer {token}"}


def registration(client):
    email = f"user-{uuid4().hex}@example.com"
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "Test user"},
    )
    assert response.status_code == 201, response.text
    return email, response.json()


def test_password_auth_session_rotation_expiry_and_logout(client, migrated):
    assert client.get("/api/auth/me").status_code == 401
    invalid = client.post(
        "/api/auth/register",
        json={"email": "bad", "password": "short secret", "display_name": ""},
    )
    assert invalid.status_code == 422 and "short secret" not in invalid.text
    email, result = registration(client)
    access = result["access_token"]
    original = client.cookies.get(REFRESH_COOKIE, path="/api/auth")
    assert (
        client.post("/api/auth/refresh", headers={"Origin": "https://other.example"}).status_code
        == 403
    )

    with Session(migrated) as session:
        password_hash = session.scalar(select(PasswordCredential.password_hash))
        assert password_hash.startswith("$argon2id$") and PASSWORD not in password_hash
        assert session.get(SessionToken, original) is None
        assert session.get(SessionToken, digest(original)) is not None

    assert client.get("/api/auth/me", headers=authorization(access)).json()["email"] == email
    updated = client.patch(
        "/api/auth/me", headers=authorization(access), json={"display_name": "Updated"}
    )
    assert updated.json()["display_name"] == "Updated"
    with migrated.begin() as conn:
        conn.execute(
            update(SessionToken)
            .where(SessionToken.digest == digest(access))
            .values(expires_at=now() - timedelta(seconds=1))
        )
    assert client.get("/api/auth/me", headers=authorization(access)).status_code == 401

    refreshed = client.post("/api/auth/refresh")
    assert refreshed.status_code == 200
    cookie = refreshed.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict"))
    assert client.cookies.get(REFRESH_COOKIE, path="/api/auth") != original
    rotated_access = refreshed.json()["access_token"]
    replay = client.post("/api/auth/refresh", headers={"Cookie": f"{REFRESH_COOKIE}={original}"})
    assert replay.status_code == 401
    assert client.get("/api/auth/me", headers=authorization(rotated_access)).status_code == 401

    login = client.post("/api/auth/login", json={"email": email.upper(), "password": PASSWORD})
    assert login.status_code == 200
    access = login.json()["access_token"]
    changed = client.post(
        "/api/auth/password",
        headers=authorization(access),
        json={"current_password": PASSWORD, "new_password": PASSWORD + "-new"},
    )
    assert changed.status_code == 204
    assert client.get("/api/auth/me", headers=authorization(access)).status_code == 401
    assert (
        client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code
        == 401
    )
    login = client.post("/api/auth/login", json={"email": email, "password": PASSWORD + "-new"})
    access = login.json()["access_token"]
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me", headers=authorization(access)).status_code == 401
    assert client.post("/api/auth/refresh").status_code == 401
    with Session(migrated) as session:
        events = set(session.scalars(select(AuthEvent.event)))
        assert {
            "auth.registered",
            "auth.refresh_replayed",
            "auth.password_changed",
            "auth.logout",
        } <= events


def test_expired_refresh_and_durable_rate_limit(client, migrated, monkeypatch):
    _, account = registration(client)
    refresh = client.cookies.get(REFRESH_COOKIE, path="/api/auth")
    with migrated.begin() as conn:
        conn.execute(
            update(SessionToken)
            .where(SessionToken.digest == digest(refresh))
            .values(expires_at=now() - timedelta(seconds=1))
        )
    assert client.post("/api/auth/refresh").status_code == 401
    assert (
        client.get("/api/auth/me", headers=authorization(account["access_token"])).status_code
        == 200
    )
    fixed_time = now()
    monkeypatch.setattr("backend.auth.core.now", lambda: fixed_time)
    email = f"absent-{uuid4().hex}@example.com"
    for _ in range(10):
        assert (
            client.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code
            == 401
        )
    limited = client.post("/api/auth/login", json={"email": email, "password": "wrong"})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0


def test_organization_permissions_and_cross_tenant_access(client, migrated):
    _, a = registration(client)
    _, b = registration(client)
    admin = authorization(a["access_token"])
    outsider = authorization(b["access_token"])
    suffix = uuid4().hex
    one = client.post(
        "/api/organizations", headers=admin, json={"name": "First", "slug": "first-" + suffix}
    )
    two = client.post(
        "/api/organizations", headers=outsider, json={"name": "Second", "slug": "second-" + suffix}
    )
    assert one.status_code == two.status_code == 201
    first, second = one.json()["id"], two.json()["id"]
    external_id = uuid4().int % (2**61) + 1
    with organization_session(migrated, UUID(first), UUID(a["user_id"])) as session:
        first_repo = seed_repository(session, external_id)
    with organization_session(migrated, UUID(second), UUID(b["user_id"])) as session:
        second_repo = seed_repository(session, external_id + 1)

    first_path = f"/api/organizations/{first}"
    second_path = f"/api/organizations/{second}"
    path = f"{first_path}/repositories/{first_repo.id}"
    member = f"{first_path}/members/{b['user_id']}"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=outsider).status_code == 403
    assert (
        client.get(f"{first_path}/repositories/{second_repo.id}", headers=admin).status_code == 404
    )
    assert client.get(f"{second_path}/repositories", headers=admin).status_code == 403
    assert client.put(member, headers=outsider, json={"role": "administrator"}).status_code == 403
    assert client.delete(f"{first_path}/members/{a['user_id']}", headers=admin).status_code == 409

    for role, qa, risk, audit in [
        ("developer", 403, 200, 403),
        ("qa_engineer", 200, 403, 403),
        ("engineering_manager", 200, 200, 200),
        ("administrator", 200, 200, 200),
    ]:
        assert client.put(member, headers=admin, json={"role": role}).status_code == 204
        assert client.get(path, headers=outsider).status_code == 200
        assert client.get(path + "/test-executions", headers=outsider).status_code == qa
        versioned_tests = path.replace("/api/", "/api/v1/") + f"/builds/{uuid4()}/tests"
        assert client.get(versioned_tests, headers=outsider).status_code == (
            403 if qa == 403 else 404
        )
        assert client.get(path + "/risk-predictions", headers=outsider).status_code == risk
        assert client.get(first_path + "/audit-events", headers=outsider).status_code == audit

    with Session(migrated) as db, db.begin():
        db.execute(
            update(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == UUID(first),
                OrganizationMembership.user_id == UUID(b["user_id"]),
            )
            .values(role="viewer")
        )
        notice = Notification(
            organization_id=UUID(first),
            recipient_id=UUID(b["user_id"]),
            kind="audit",
            payload={},
        )
        db.add(notice)
        db.flush()
        notice_id = notice.id
    with organization_session(migrated, UUID(first), UUID(a["user_id"])) as db:
        assert db.get(Notification, notice_id) is None
    notice_url = first_path.replace("/api/", "/api/v1/") + f"/notifications/{notice_id}/read"
    assert client.put(notice_url, headers=admin).status_code == 404
    marked = client.put(notice_url, headers=outsider)
    assert marked.status_code == 200 and marked.json()["read_at"]
    assert client.delete(member, headers=admin).status_code == 204
    assert client.get(path, headers=outsider).status_code == 403


def test_github_state_binding_pkce_replay_and_no_email_autolink(client, monkeypatch):
    settings = Settings(ORIGIN, True, "example-id", "example-secret")
    monkeypatch.setattr(main.app.state, "auth_settings", settings)

    def start():
        result = client.get("/api/auth/github/start", follow_redirects=False)
        payload = parse_qs(urlsplit(result.headers["location"]).query)
        assert payload["code_challenge_method"] == ["S256"]
        assert len(payload["code_challenge"][0]) == 43
        return payload["state"][0], client.cookies[OAUTH_COOKIE]

    state, browser = start()
    intercepted = client.get(
        "/api/auth/github/callback",
        params={"state": state, "code": "code"},
        headers={"Cookie": f"{OAUTH_COOKIE}=invalid"},
        follow_redirects=False,
    )
    assert intercepted.headers["location"] == "/login?github=failed"

    private_email = f"github-{uuid4().hex}@example.com"
    calls = []

    def identity(_settings, code, verifier):
        calls.append((code, verifier))
        return uuid4().int % (2**61) + 1, private_email, "GitHub test"

    monkeypatch.setattr(github, "github_identity", identity)
    callback = "/api/auth/github/callback"
    params = {"state": state, "code": "code"}
    headers = {"Cookie": f"{OAUTH_COOKIE}={browser}"}
    assert (
        client.get(callback, params=params, headers=headers, follow_redirects=False).headers[
            "location"
        ]
        == "/profile"
    )
    assert len(calls) == 1 and len(calls[0][1]) == 43
    assert (
        client.get(callback, params=params, headers=headers, follow_redirects=False).headers[
            "location"
        ]
        == "/login?github=failed"
    )
    assert len(calls) == 1
    token = client.post("/api/auth/refresh").json()["access_token"]
    assert client.get("/api/auth/me", headers=authorization(token)).json()["github_connected"]

    local_email, _ = registration(client)
    monkeypatch.setattr(github, "github_identity", lambda *_: (1, local_email, "Other"))
    second_state, _ = start()
    response = client.get(
        callback, params={"state": second_state, "code": "code"}, follow_redirects=False
    )
    assert response.headers["location"] == "/login?github=failed"


def test_github_exchange_requests_provider_identity(monkeypatch):
    settings = Settings(ORIGIN, True, "client-id", "client-secret")

    def provider(request):
        if request.url.host == "github.com":
            params = parse_qs(request.content.decode())
            assert params["code_verifier"] == ["test-verifier"]
            assert params["redirect_uri"] == [settings.callback]
            return httpx.Response(200, json={"access_token": "example-token"})
        assert request.headers["Authorization"] == "Bearer example-token"
        if request.url.path == "/user":
            return httpx.Response(200, json={"id": 500, "login": "octocat"})
        assert request.url.path == "/user/emails"
        return httpx.Response(
            200,
            json=[
                {"email": "unverified@example.com", "primary": True, "verified": False},
                {"email": "verified@example.com", "primary": True, "verified": True},
            ],
        )

    browser = httpx.Client(transport=httpx.MockTransport(provider))
    monkeypatch.setattr(github.httpx, "Client", lambda **_: browser)
    assert github.github_identity(settings, "test-code", "test-verifier") == (
        500,
        "verified@example.com",
        "octocat",
    )
