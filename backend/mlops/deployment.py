import json
import os
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from xgboost.core import XGBoostError

from backend.auth.organizations import normalized_role
from backend.database.models import ModelDeployment, ModelVersion
from backend.database.services import AuditService
from backend.prediction.runtime import TASK, artifact_file, digest, load_model

ROOT = Path(__file__).resolve().parents[2]
LOAD_ERRORS = (OSError, ValueError, KeyError, TypeError, EOFError, ImportError, XGBoostError)


def job_directory(organization, job):
    root = Path(os.getenv("CODEPULSE_JOB_ARTIFACTS") or ROOT / ".dataset-work/jobs")
    return root / str(UUID(str(organization))) / str(UUID(str(job)))


def latest(session):
    return session.scalar(
        select(ModelDeployment)
        .where(ModelDeployment.organization_id == session.info["organization_id"])
        .order_by(ModelDeployment.generation.desc())
        .limit(1)
    )


def load_bundle(path, metadata_digest, reference_digest):
    if digest(artifact_file(path / "metadata.json", 1048576)) != metadata_digest:
        raise ValueError("Unexpected model metadata digest")
    reference = artifact_file(path / "training-reference.json", 1048576)
    if digest(reference) != reference_digest:
        raise ValueError("Unexpected training reference digest")
    return load_model(path), json.loads(reference.read_text(encoding="utf-8"))


cached_bundle = lru_cache(maxsize=12)(load_bundle)


def bundle(record, *, refresh=False):
    info = record.registry_info
    if not info:
        raise ValueError("Model lacks registered provenance")
    reader = load_bundle if refresh else cached_bundle
    model, reference = reader(
        job_directory(record.organization_id, info["job_id"]) / "model",
        info["metadata_sha256"],
        info["reference_sha256"],
    )
    if model.metadata["model_version"] != record.version:
        raise ValueError("Unexpected model version")
    return model, reference


def resolve(session, fallback):
    deployment = latest(session)
    if deployment is None or deployment.model_version_id is None:
        return fallback
    try:
        record = session.get(ModelVersion, deployment.model_version_id)
        return bundle(record)[0] if record else None
    except LOAD_ERRORS:
        return None


def change_deployment(session, *, action, target, generation, reason, fallback):
    if normalized_role(session.info["role"]) != "administrator":
        raise HTTPException(403, "Administrator permission required")
    organization = session.info["organization_id"]
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 912))"),
        {"key": str(organization)},
    )
    current = latest(session)
    current_generation = current.generation if current else 0
    current_target = current.model_version_id if current else None
    if generation != current_generation:
        raise HTTPException(409, {"code": "deployment_generation_changed"})
    if current_target == target:
        raise HTTPException(409, {"code": "model_already_active"})
    if target is None:
        if action != "rollback" or fallback is None:
            raise HTTPException(409, {"code": "deployment_target_unavailable"})
    else:
        record = session.get(ModelVersion, target)
        if record is None or record.model_name != TASK:
            raise HTTPException(404, {"code": "model_version_not_found"})
        if action == "promote":
            if not record.registry_info or not record.registry_info["validation"]["eligible"]:
                raise HTTPException(409, {"code": "model_validation_failed"})
        elif (
            session.scalar(
                select(ModelDeployment.id)
                .where(
                    ModelDeployment.organization_id == organization,
                    ModelDeployment.model_version_id == target,
                    ModelDeployment.action == "promote",
                )
                .limit(1)
            )
            is None
        ):
            raise HTTPException(409, {"code": "model_was_never_approved"})
        try:
            bundle(record, refresh=True)
        except LOAD_ERRORS:
            raise HTTPException(409, {"code": "deployment_artifact_unavailable"}) from None
    event = ModelDeployment(
        organization_id=organization,
        approved_by=session.info["actor_id"],
        generation=current_generation + 1,
        model_version_id=target,
        action=action,
        reason=reason,
    )
    session.add(event)
    session.flush()
    AuditService(session).record(
        f"model.{action}",
        "model_deployment",
        event.id,
        details={
            "generation": event.generation,
            "reason": reason,
            "model_id": str(target) if target else None,
        },
    )
    return event
