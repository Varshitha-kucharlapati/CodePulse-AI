from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.database.models import FeatureSnapshot, ModelVersion
from backend.database.services import Explanation, PredictionService
from backend.features.schema import instant
from backend.prediction.runtime import TASK, model_filename


def register_version(session, model, artifact_uri):
    organization = session.info["organization_id"]
    version = model.metadata["model_version"]
    checksum = model.metadata["sha256"][model_filename(model.metadata["family"])]
    filters = dict(organization_id=organization, model_name=TASK, version=version)
    session.execute(
        insert(ModelVersion)
        .values(
            **filters,
            artifact_uri=artifact_uri,
            artifact_digest=checksum,
        )
        .on_conflict_do_nothing(index_elements=["organization_id", "model_name", "version"])
    )
    entry = session.scalar(select(ModelVersion).filter_by(**filters))
    if entry.artifact_digest != checksum:
        raise ValueError("Model version is already registered with a different digest")
    return entry


def save_prediction(session, repository, model, row, prediction, explanation, *, latency, source):
    organization = session.info["organization_id"]
    version = prediction["model_version"]
    entry = register_version(session, model, f"codepulse:deployed:{version}")
    snapshot = FeatureSnapshot(
        organization_id=organization,
        repository_id=repository,
        commit_sha=row["sha"],
        schema_version=row["schema_version"],
        captured_at=instant(row["prediction_at"]),
        features=row,
    )
    session.add(snapshot)
    session.flush()
    return (
        PredictionService(session)
        .record(
            repository_id=repository,
            commit_sha=row["sha"],
            model_version_id=entry.id,
            feature_snapshot_id=snapshot.id,
            risk_score=prediction["failure_probability"],
            inference_ms=latency,
            decision_threshold=prediction["threshold"],
            inference_source=source,
            explanations=(Explanation(explanation["method"], "1", explanation),),
        )
        .id
    )
