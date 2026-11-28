from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend import main

ORIGIN = "http://localhost:5173"
PUBLIC = {
    ("POST", "/api/v1/github/webhook"): 503,
    ("GET", "/api/v1/auth/options"): 200,
    ("POST", "/api/v1/auth/register"): 422,
    ("POST", "/api/v1/auth/login"): 422,
    ("POST", "/api/v1/auth/refresh"): 401,
    ("POST", "/api/v1/auth/logout"): 204,
    ("GET", "/api/v1/auth/github/start"): 503,
    ("GET", "/api/v1/auth/github/callback"): 303,
    ("GET", "/api/v1/health/live"): 200,
    ("GET", "/api/v1/health/ready"): 200,
}


@pytest.mark.postgres
def test_every_documented_operation_enforces_its_public_or_private_contract(monkeypatch, migrated):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "")
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_ID", "")
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_SECRET", "")
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        paths = api.get("/api/v1/openapi.json").json()["paths"]
        count = protected = 0
        public = set()
        for template, methods in paths.items():
            for method, operation in methods.items():
                count += 1
                key = (method.upper(), template)
                if operation.get("security"):
                    expected = 401
                    protected += 1
                else:
                    assert key in PUBLIC, f"Unreviewed public API {key}"
                    expected = PUBLIC[key]
                    public.add(key)
                values = {
                    item["name"]: (
                        "a" * 40
                        if item["name"] == "sha"
                        else "1"
                        if item["schema"].get("type") == "integer"
                        else str(uuid4())
                    )
                    for item in operation.get("parameters", ())
                    if item["in"] == "path"
                }
                response = api.request(
                    key[0],
                    template.format(**values),
                    follow_redirects=False,
                    json={} if "requestBody" in operation else None,
                )
                assert response.status_code == expected, (key, response.text)
                if expected >= 400:
                    assert (
                        response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
                    )
        assert public == PUBLIC.keys()
        print(f"OpenAPI census: {len(paths)} paths, {count} operations, {protected} protected")
