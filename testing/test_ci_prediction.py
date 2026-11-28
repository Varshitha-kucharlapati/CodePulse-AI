import json
import math
import shutil
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_database_integration import seed_repository
from xgboost import Booster, DMatrix

from backend import main
from backend.database.models import CIBuild, Commit
from backend.database.session import organization_session
from backend.features import build_features
from backend.features.preprocessing import transform
from backend.features.schema import iso
from backend.prediction.explanations import local
from backend.prediction.routes import outcome_history
from backend.prediction.runtime import DEFAULT_PATH, calibrated, load_model
from backend.prediction.training import validation_stages

ORIGIN = "http://localhost:5173"
CURRENT = "a" * 40
PRIOR = "b" * 40


@pytest.mark.parametrize("outcomes", [(0,), (1,), (0, 0, 1, 0, 1, 1)])
def test_native_xgboost_matches_reported_probability_and_threshold(outcomes):
    metadata = json.loads((DEFAULT_PATH / "metadata.json").read_text(encoding="utf-8"))
    native = Booster(params={"nthread": 1})
    native.load_model(DEFAULT_PATH / "model.json")
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    past = iso(timestamp - timedelta(hours=1))
    records = [
        {
            "id": str(index),
            "kind": "build",
            "repository": "fixture/repo",
            "sha": f"{index:040x}",
            "value": outcome,
            "occurred_at": past,
            "available_at": past,
        }
        for index, outcome in enumerate(outcomes)
    ]
    row = build_features(
        {
            "id": "target",
            "repository": "fixture/repo",
            "sha": CURRENT,
            "prediction_at": iso(timestamp),
            "history": records,
        }
    )["commit"]
    model = load_model(DEFAULT_PATH)
    columns = np.asarray([transform(row, model.preprocessor)["values"]], dtype=np.float32)
    score = float(native.predict(DMatrix(columns, nthread=1))[0])
    calibration = metadata["calibration"]
    if calibration["kind"] == "sigmoid":
        score = 1 / (1 + math.exp(-(calibration["intercept"] + score * calibration["slope"])))
    actual = model.predict(row)
    assert actual["failure_probability"] == pytest.approx(score, abs=1e-7)
    assert actual["prediction"] == ("failure" if score >= metadata["threshold"] else "pass")
    assert actual["model_version"] == metadata["model_version"]


def test_artifact_dispatch_is_real_and_integrity_checked(tmp_path):
    model = load_model()
    timestamp = datetime.now(UTC)
    event_time = iso(timestamp - timedelta(days=1))
    row = build_features(
        {
            "id": "fixture",
            "repository": "example/repo",
            "sha": CURRENT,
            "prediction_at": iso(timestamp),
            "history": [
                {
                    "kind": "build",
                    "repository": "example/repo",
                    "sha": PRIOR,
                    "id": "prior",
                    "value": 1,
                    "occurred_at": event_time,
                    "available_at": event_time,
                }
            ],
        }
    )["commit"]
    first = model.predict(row)
    assert first == model.predict(row)
    assert first["model_version"] == model.metadata["model_version"]
    assert 0 <= first["failure_probability"] <= 1
    importance = model.global_importance
    assert importance["sample_count"] == model.metadata["training"]["rows"]
    assert importance["model_version"] == first["model_version"]
    assert importance["features"][0]["mean_absolute_contribution"] > 0
    explanation = local(model, row, first, [])
    assert explanation["method"] == "tree_shap"
    assert explanation["baseline"] + sum(
        factor["contribution"] for factor in explanation["factors"]
    ) == pytest.approx(explanation["raw_output"])
    assert calibrated(explanation["raw_probability"], explanation["calibration"]) == pytest.approx(
        first["failure_probability"]
    )
    shutil.copytree(DEFAULT_PATH, tmp_path / "artifact")
    artifact = tmp_path / "artifact"
    (artifact / "global-importance.json").write_text("{}", encoding="utf-8")
    assert load_model(artifact).global_importance is None
    preprocessor = artifact / "preprocessing.json"
    preprocessor.write_text(json.dumps({"tampered": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        load_model(artifact)


def test_validation_stages_drop_shared_commits_and_delayed_outcomes():
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for index in range(30):
        timestamp = origin + timedelta(days=index)
        rows.append(
            {
                "id": str(index),
                "group": "shared" if index in (1, 25) else str(index),
                "target": index % 2,
                "prediction_at": iso(timestamp),
                "available_at": iso(timestamp + timedelta(days=20 if index == 2 else 0)),
            }
        )
    cohorts = validation_stages(rows, (0.4, 0.7))
    assert not {"1", "2", "25"} & {row["id"] for group in cohorts.values() for row in group}
    assert max(row["available_at"] for row in cohorts["tune"]) < min(
        row["prediction_at"] for row in cohorts["calibrate"]
    )


@pytest.mark.postgres
def test_prediction_api_uses_scoped_verified_history_or_abstains(monkeypatch, migrated):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:

        def provision():
            value = uuid4().hex
            registration = client.post(
                "/api/auth/register",
                json={
                    "email": f"{value}@example.com",
                    "display_name": "Predictor",
                    "password": "test-only-password-123",
                },
            ).json()
            headers = {"Authorization": f"Bearer {registration['access_token']}"}
            org = client.post(
                "/api/v1/organizations", headers=headers, json={"name": "Predict", "slug": value}
            ).json()
            return UUID(org["id"]), UUID(registration["user_id"]), headers

        org, actor, headers = provision()
        other_org, _, outsider = provision()
        past = datetime.now(UTC) - timedelta(days=2)
        with organization_session(migrated, org, actor) as session:
            repository = seed_repository(session, uuid4().int % (2**62) + 1)
            for commit in (CURRENT, PRIOR):
                session.add(
                    Commit(
                        organization_id=org,
                        repository_id=repository.id,
                        sha=commit,
                        message="source",
                        authored_at=past,
                        committed_at=past,
                    )
                )
            session.flush()
            # A completed build for the target SHA cannot be a predictor.
            session.add(
                CIBuild(
                    organization_id=org,
                    repository_id=repository.id,
                    commit_sha=CURRENT,
                    provider="github_actions",
                    external_run_id="1",
                    status="completed",
                    conclusion="failure",
                    github_run={
                        "head_sha": CURRENT,
                        "run_started_at": iso(past),
                        "updated_at": iso(past + timedelta(minutes=1)),
                    },
                )
            )
        url = f"/api/v1/organizations/{org}/repositories/{repository.id}/predictions/ci-failure"
        request = {"commit_sha": CURRENT}
        assert main.app.state.ci_model is not None
        assert client.post(url, json=request).status_code == 401
        assert client.post(url, headers=outsider, json=request).status_code == 403
        assert (
            client.post(
                url.replace(str(org), str(other_org)), headers=outsider, json=request
            ).status_code
            == 404
        )
        response = client.post(url, headers=headers, json=request)
        assert response.status_code == 422
        assert response.json()["status"] == "insufficient_data"
        assert "failure_probability" not in response.json()
        with organization_session(migrated, org, actor) as session:
            session.add(
                CIBuild(
                    organization_id=org,
                    repository_id=repository.id,
                    commit_sha=PRIOR,
                    provider="github_actions",
                    external_run_id="2",
                    status="completed",
                    conclusion="success",
                    github_run={
                        "head_sha": PRIOR,
                        "run_started_at": iso(past),
                        "updated_at": iso(past + timedelta(minutes=1)),
                    },
                )
            )
        predicted = client.post(url, headers=headers, json=request)
        assert predicted.status_code == 200, predicted.text
        body = predicted.json()
        timestamp = datetime.fromisoformat(body["prediction_at"])
        with organization_session(migrated, org, actor) as session:
            history = outcome_history(session, org, repository.id, CURRENT, timestamp)
        assert len(history) == 1 and history[0]["value"] == 0
        features = build_features(
            {
                "id": CURRENT,
                "sha": CURRENT,
                "repository": str(repository.id),
                "prediction_at": iso(timestamp),
                "history": history,
            }
        )["commit"]
        assert (
            body["failure_probability"]
            == main.app.state.ci_model.predict(features)["failure_probability"]
        )
        root = url.removesuffix("/ci-failure")
        saved = client.get(root, headers=headers).json()["items"]
        assert saved[0]["id"] == body["prediction_id"]
        assert saved[0]["risk_score"] == body["failure_probability"]
        detail_path = root + "/" + body["prediction_id"]
        assert client.get(detail_path, headers=headers).json() == saved[0]
        path = detail_path + "/explanations"
        assert client.get(path, headers=headers).json()[0]["result"]["method"] == "tree_shap"
        assert client.get(path, headers=outsider).status_code == 403
        assert body["commit_sha"] == CURRENT
        explanation = body["explanation"]
        assert explanation["history"]["build_count"] == 1
        assert explanation["history"]["failure_count"] == 0
        assert explanation["history"]["recent_attempts"][0]["commit_sha"] == PRIOR
        assert "limited_build_history" in explanation["uncertainty"]["warnings"]
        assert calibrated(
            explanation["raw_probability"], explanation["calibration"]
        ) == pytest.approx(body["failure_probability"])
        assert body["global_importance"]["model_version"] == body["model_version"]
        monkeypatch.setattr(main.app.state, "ci_model", None)
        unavailable = client.post(url, headers=headers, json=request)
        assert unavailable.status_code == 503 and "failure_probability" not in unavailable.json()
