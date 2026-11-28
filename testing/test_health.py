import re
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError

from backend import main


@pytest.fixture
def client(monkeypatch):
    connection = Mock()
    connection.exec_driver_sql.return_value.scalar_one.return_value = "UTF8"
    engine = Mock()

    @contextmanager
    def connect():
        yield connection

    engine.connect = connect
    monkeypatch.setattr(main, "make_engine", lambda: engine)
    with TestClient(main.app) as client:
        yield client, connection, engine


def test_liveness(client):
    http, connection, _ = client
    response = http.get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    connection.exec_driver_sql.assert_not_called()


def test_readiness_queries_database(client):
    http, connection, _ = client
    response = http.get("/api/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}
    connection.exec_driver_sql.assert_called_once_with("SHOW server_encoding")


def test_readiness_returns_503_when_database_is_unavailable(client):
    http, _, engine = client

    @contextmanager
    def unavailable():
        raise TimeoutError
        yield

    engine.connect = unavailable
    response = http.get("/api/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down"}
    assert http.get("/api/health/live").status_code == 200


def test_readiness_explains_unsupported_database_encoding(client):
    http, connection, _ = client
    connection.exec_driver_sql.return_value.scalar_one.return_value = "WIN1252"
    response = http.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_encoding_unsupported"
    assert response.json()["database"] == "incompatible"


def test_openapi_viewers_pin_assets_and_protect_swagger_initialization(client):
    http, _, _ = client
    swagger = http.get("/api/v1/docs")
    other = http.get("/api/v1/docs")
    redoc = http.get("/api/v1/redoc")
    assert swagger.status_code == other.status_code == redoc.status_code == 200
    nonce = re.search(r'<script nonce="([^"]+)">', swagger.text)[1]
    assert f"'nonce-{nonce}'" in swagger.headers["content-security-policy"]
    assert nonce not in other.text
    assert "'unsafe-inline'" not in swagger.headers["content-security-policy"]
    assert swagger.text.count('integrity="sha384-') == 2
    assert redoc.text.count('integrity="sha384-') == 1
    assert "/api/v1/openapi.json" in swagger.text and "/api/v1/openapi.json" in redoc.text
    assert "text/html" in swagger.headers["content-type"]
