import json
import shutil
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_database_integration import seed_repository
from test_github_integration import setup_org

from backend import main
from backend.database.models import CIBuild, Commit, FeatureSnapshot, RiskPrediction
from backend.database.session import organization_session
from backend.features.schema import VERSION, iso
from backend.mlops.deployment import job_directory
from backend.mlops.monitoring import drift
from backend.mlops.reference import reference
from backend.prediction.runtime import DEFAULT_PATH, digest, load_model
from backend.prediction.service import register_version

ORIGIN = "http://localhost:5173"


def test_drift_requires_comparable_samples_and_detects_distribution_shift(monkeypatch):
    from types import SimpleNamespace

    rows = [
        {"schema_version": VERSION, "features": {"features": {"prior_builds_30d": 100}}}
        for _ in range(35)
    ]
    training = reference(
        [{"features": {"prior_builds_30d": 1, "prior_build_failure_rate_30d": 0.25}}] * 100,
        VERSION,
    )
    model = SimpleNamespace(registry_info={"job_id": "fixture"})
    monkeypatch.setattr("backend.mlops.monitoring.bundle", lambda _: (None, training))
    assert drift(rows[:29], model)[0]["status"] == "insufficient_samples"
    shifted = drift(rows, model)
    assert shifted[0]["status"] == "drift_detected"
    assert shifted[0]["psi"] > 0.25
    assert drift(rows, None)[0]["status"] == "training_reference_unavailable"


@pytest.mark.postgres
def test_reviewed_switch_rollback_and_verified_monitoring(monkeypatch, migrated, tmp_path):
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("CODEPULSE_JOB_ARTIFACTS", str(tmp_path))
    now = datetime.now(UTC)
    observed = now - timedelta(hours=3)
    started, finished = observed + timedelta(minutes=10), observed + timedelta(minutes=11)
    shas = ["a" * 40, "b" * 40, "c" * 40, "d" * 40]
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, owner = setup_org(api, "mlops-" + uuid4().hex)
        other, outsider = setup_org(api, "outside-" + uuid4().hex)
        root = f"/api/v1/organizations/{org}"
        deploy = root + "/mlops/deployments"
        monitor = root + "/mlops/monitoring"
        baseline = api.get(root + "/models/active", headers=owner).json()["model_version"]

        # This isolated control-plane fixture deliberately tests a vetted approval record.
        # The actual benchmark and rejection are verified in test_versioned_api.
        job = uuid4()
        artifact = job_directory(org, job) / "model"
        shutil.copytree(DEFAULT_PATH, artifact)
        metadata_path = artifact / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["model_version"] = "ci-approval-fixture"
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        profile = reference(
            [{"features": {"prior_builds_30d": 1, "prior_build_failure_rate_30d": 0}}] * 40,
            VERSION,
        )
        baseline_path = artifact / "training-reference.json"
        baseline_path.write_text(json.dumps(profile), encoding="utf-8")
        with organization_session(migrated, UUID(org), None) as session:
            repo = seed_repository(session, uuid4().int % (2**62) + 1)
            for sha in shas:
                session.add(
                    Commit(
                        organization_id=UUID(org),
                        repository_id=repo.id,
                        sha=sha,
                        message="fixture",
                        authored_at=observed,
                        committed_at=observed,
                    )
                )
            version = register_version(session, load_model(artifact), "models:/fixture/1")
            version.registry_info = {
                "job_id": str(job),
                "metadata_sha256": digest(metadata_path),
                "reference_sha256": digest(baseline_path),
                "feature_schema_version": VERSION,
                "validation": {"eligible": True},
            }
            session.flush()
            version_id = str(version.id)
            repo_id = str(repo.id)
            for sha, value, issued in (
                (shas[0], 0.9, observed),
                (shas[0], 0.8, observed + timedelta(minutes=15)),
                (shas[1], 0.1, observed),
                (shas[2], 0.3, observed),
            ):
                row = FeatureSnapshot(
                    organization_id=UUID(org),
                    repository_id=repo.id,
                    commit_sha=sha,
                    schema_version=VERSION,
                    captured_at=issued,
                    features={"features": {"prior_builds_30d": 5}},
                )
                session.add(row)
                session.flush()
                session.add(
                    RiskPrediction(
                        organization_id=UUID(org),
                        repository_id=repo.id,
                        commit_sha=sha,
                        model_version_id=version.id,
                        feature_snapshot_id=row.id,
                        risk_score=value,
                        inference_ms=2,
                        decision_threshold=metadata["threshold"],
                        inference_source="github",
                        created_at=issued,
                    )
                )
            for index, (sha, conclusion, start, end) in enumerate(
                (
                    (
                        shas[0],
                        "success",
                        observed - timedelta(days=1),
                        observed - timedelta(hours=23),
                    ),
                    (shas[0], "failure", started, finished),
                    (shas[1], "success", started, finished),
                )
            ):
                session.add(
                    CIBuild(
                        organization_id=UUID(org),
                        repository_id=repo.id,
                        commit_sha=sha,
                        provider="github_actions",
                        external_run_id=str(index),
                        status="completed",
                        conclusion=conclusion,
                        started_at=start,
                        github_run={
                            "head_sha": sha,
                            "run_started_at": iso(start),
                            "updated_at": iso(end),
                        },
                    )
                )
        payload = {
            "expected_generation": 0,
            "model_version_id": version_id,
            "reason": "Review approved fixture",
        }
        assert api.post(deploy + "/promote", headers=outsider, json=payload).status_code == 403
        promoted = api.post(deploy + "/promote", headers=owner, json=payload)
        assert promoted.status_code == 201, promoted.text
        assert promoted.json()["generation"] == 1
        assert api.post(deploy + "/promote", headers=owner, json=payload).status_code == 409
        active = api.get(root + "/models/active", headers=owner).json()
        assert active["model_version"] == metadata["model_version"]
        assert (
            api.get(f"/api/v1/organizations/{other}/models/active", headers=outsider).json()[
                "model_version"
            ]
            == baseline
        )
        prediction = api.post(
            root + f"/repositories/{repo_id}/predictions/ci-failure",
            headers=owner,
            json={"commit_sha": shas[3]},
        )
        assert prediction.status_code == 200, prediction.text
        assert prediction.json()["model_version"] == metadata["model_version"]

        response = api.get(monitor, headers=owner, params={"model_id": version_id})
        assert response.status_code == 200, response.text
        data = response.json()
        stats, performance = data["prediction_statistics"], data["verified_performance"]
        assert stats["count"] == stats["latency_samples"] == sum(stats["distribution"]) == 5
        assert stats["sources"] == {"github": 4, "api": 1}
        assert stats["latency_p50_ms"] >= 0
        assert performance["eligible_predictions"] == 4
        assert performance["verified_outcomes"] == 2
        assert performance["awaiting_or_unmatched"] == 2
        assert performance["metrics"]["roc_auc"] == 1
        assert performance["metrics"]["brier"] == pytest.approx(0.01)
        assert data["feature_drift"][0]["status"] == "insufficient_samples"
        assert api.get(monitor, headers=outsider).status_code == 403
        assert (
            api.get(
                f"/api/v1/organizations/{other}/mlops/monitoring",
                headers=outsider,
                params={"model_id": version_id},
            ).status_code
            == 404
        )

        rolled_back = api.post(
            deploy + "/rollback",
            headers=owner,
            json=payload
            | {
                "expected_generation": 1,
                "model_version_id": None,
            },
        )
        assert rolled_back.status_code == 201, rolled_back.text
        assert api.get(root + "/models/active", headers=owner).json()["model_version"] == baseline
        assert [row["generation"] for row in api.get(deploy, headers=owner).json()] == [2, 1]
