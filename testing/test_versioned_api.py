import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mlflow.tracking import MlflowClient
from test_github_integration import setup_org

from backend import main
from backend.jobs.service import claim, unlock
from backend.jobs.worker import work_once

ORIGIN = "http://localhost:5173"


@pytest.mark.postgres
def test_versioned_model_training_auth_pagination_and_worker_recovery(
    monkeypatch, migrated, tmp_path
):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("CODEPULSE_JOB_ARTIFACTS", str(tmp_path))
    local_uri = f"sqlite:///{(tmp_path / 'tracking.db').as_posix()}"
    uri = os.getenv("CODEPULSE_TEST_MLFLOW_URL") or local_uri
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.chdir(tmp_path)
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        schema = api.get("/api/v1/openapi.json").json()
        assert not any(not path.startswith("/api/v1/") for path in schema["paths"])
        assert schema["paths"]["/api/v1/users/me"]["get"]["security"] == [{"HTTPBearer": []}]
        assert api.get("/api/v1/docs").status_code == 200
        org, actor = setup_org(api, "model-" + uuid4().hex)
        other, outsider = setup_org(api, "outside-" + uuid4().hex)
        profile = api.patch("/api/v1/users/me", headers=actor, json={"display_name": "Builder"})
        assert profile.json()["display_name"] == "Builder"
        assert api.post("/api/v1/auth/refresh").status_code == 200
        root = f"/api/v1/organizations/{org}"
        invalid = api.get(root + "/notifications?limit=101", headers=actor)
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "validation_error"
        assert invalid.json()["error"]["request_id"] == invalid.headers["X-Request-ID"]
        active_before = api.get(root + "/models/active", headers=actor).json()

        def submit():
            return api.post(root + "/models/training-jobs", headers=actor)

        with ThreadPoolExecutor(max_workers=2) as threads:
            first, duplicate = list(threads.map(lambda _: submit(), range(2)))
        assert first.status_code == duplicate.status_code == 202, first.text
        assert first.json()["id"] == duplicate.json()["id"]
        status_url = first.headers["Location"]
        assert api.get(status_url, headers=outsider).status_code == 403
        assert api.get(status_url.replace(org, other), headers=outsider).status_code == 404
        assert api.get(status_url, headers=actor).json()["status"] == "queued"
        with ThreadPoolExecutor(max_workers=2) as threads:
            assert sorted(threads.map(lambda _: work_once(migrated), range(2))) == [False, True]
        completed = api.get(status_url, headers=actor).json()
        assert completed["status"] == "succeeded", completed
        assert completed["result"]["deployment"] == "candidate"
        model_url = root + "/models/" + completed["result"]["model_id"]
        assert api.get(model_url, headers=actor).json()["version"] == active_before["model_version"]
        assert completed["result"]["evaluation"]["test"]["rows"] == 80
        provenance = completed["result"]["mlflow"]
        tracking = MlflowClient(tracking_uri=uri, registry_uri=uri)
        run = tracking.get_run(provenance["run_id"])
        assert run.info.status == "FINISHED"
        assert run.inputs.dataset_inputs
        assert run.data.params["dataset_manifest_sha256"] == provenance["dataset_manifest_sha256"]
        family = completed["result"]["family"]
        assert (
            run.data.metrics[f"cross_repository.{family}.test.pr_auc_ap"]
            == (completed["result"]["evaluation"]["test"]["pr_auc_ap"])
        )
        version = tracking.get_model_version(
            provenance["registered_model"], provenance["registered_version"]
        )
        assert version.run_id == run.info.run_id
        assert "bundle/training-reference.json" in {
            item.path for item in tracking.list_artifacts(run.info.run_id, "bundle")
        }
        assert provenance["validation"]["eligible"] is False
        attempt = api.post(
            root + "/mlops/deployments/promote",
            headers=actor,
            json={
                "model_version_id": completed["result"]["model_id"],
                "expected_generation": 0,
                "reason": "Review measured test results",
            },
        )
        assert attempt.status_code == 409, attempt.text
        assert attempt.json()["error"]["code"] == "model_validation_failed"
        assert (tmp_path / org / completed["id"] / "model/metadata.json").exists()
        assert api.get(root + "/models/active", headers=actor).json() == active_before

        abandoned = submit()
        assert abandoned.json()["id"] != completed["id"]
        with migrated.connect() as connection:
            running = claim(connection)
            assert running["status"] == "queued"
            assert (
                api.get(abandoned.headers["Location"], headers=actor).json()["status"] == "running"
            )
            unlock(connection, running)
        assert work_once(migrated)
        failure = api.get(abandoned.headers["Location"], headers=actor).json()
        assert failure["error_code"] == "worker_interrupted"
        assert not (tmp_path / org / failure["id"]).exists()
        first_page = api.get(root + "/notifications?limit=1", headers=actor).json()
        next_page = api.get(
            root + "/notifications", params={"after": first_page["next_cursor"]}, headers=actor
        ).json()
        assert first_page["items"][0]["id"] != next_page["items"][0]["id"]
        assert next_page["next_cursor"] is None
