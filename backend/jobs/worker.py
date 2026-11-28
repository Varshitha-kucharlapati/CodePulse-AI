"""Run durable CodePulse jobs in a dedicated process."""

import logging
import os
import signal
from pathlib import Path
from threading import Event

from dotenv import load_dotenv

from backend.auth.organizations import normalized_role
from backend.database.models import Notification
from backend.database.session import make_engine, organization_session
from backend.github.automation.worker import work_once as work_automation
from backend.github.client import GitHubError
from backend.github.routes import SyncInput
from backend.github.service import synchronize
from backend.jobs.health import mark
from backend.jobs.service import claim, finish, unlock
from backend.logging_config import configure_logging
from backend.mlops.deployment import job_directory
from backend.mlops.tracking import tracked_training
from backend.prediction.service import register_version
from backend.prediction.training import write_json

logger = logging.getLogger("codepulse.worker")
ROOT = Path(__file__).resolve().parents[2]


def train(engine, job):
    with organization_session(engine, job["organization_id"], job["requested_by"]) as session:
        if normalized_role(session.info["role"]) != "administrator":
            raise PermissionError
    dataset = Path(os.getenv("CODEPULSE_JOB_DATASET") or ROOT / "data-processing/reference")
    config = Path(
        os.getenv("CODEPULSE_JOB_TRAINING_CONFIG") or ROOT / "machine-learning/ci-training.json"
    )
    output = job_directory(job["organization_id"], job["id"])
    candidate, report, provenance = tracked_training(
        dataset, config, output, job["organization_id"], job["id"]
    )
    with organization_session(engine, job["organization_id"], job["requested_by"]) as session:
        if normalized_role(session.info["role"]) != "administrator":
            raise PermissionError
        uri = f"models:/{provenance['registered_model']}/{provenance['registered_version']}"
        registry = register_version(session, candidate, uri)
        if registry.registry_info is None:
            registry.registry_info = provenance
            registry.artifact_uri = uri
    result = {
        "model_version": candidate.metadata["model_version"],
        "family": candidate.metadata["family"],
        "validation": candidate.metadata["validation"],
        "deployment": "candidate",
        "model_id": str(registry.id),
        "evaluation": report["plans"]["cross_repository"]["models"][candidate.metadata["family"]],
        "artifact_digest": provenance["metadata_sha256"],
        "mlflow": provenance,
    }
    write_json(output / "job-result.json", result)
    return result


def execute(engine, job):
    if job["kind"] == "repository_sync":
        settings = SyncInput.model_validate(job["payload"])
        return synchronize(
            engine,
            job["organization_id"],
            job["requested_by"],
            job["repository_id"],
            **settings.model_dump(),
        )
    return train(engine, job)


def notify(engine, job, error):
    # Notifications never contain upstream exception text, tokens, or raw logs.
    with organization_session(engine, job["organization_id"], None) as session:
        session.add(
            Notification(
                organization_id=job["organization_id"],
                recipient_id=job["requested_by"],
                kind="job_failed" if error else "job_succeeded",
                payload={"job_id": str(job["id"]), "kind": job["kind"], "error_code": error},
            )
        )


def work_once(engine):
    with engine.connect() as connection:
        try:
            job = claim(connection)
        except BaseException:
            if not connection.invalidated:
                connection.invalidate()
            raise
        if job is None:
            return False
        try:
            result, error = None, None
            if job["status"] == "running":
                error = "worker_interrupted"
            else:
                try:
                    result = execute(engine, job)
                except PermissionError:
                    error = "permission_revoked"
                except GitHubError as exc:
                    error = exc.code
                except Exception as exc:
                    error = "job_execution_failed"
                    logger.error("Job execution failed", extra={"error_type": type(exc).__name__})
            finish(connection, job, result=result, error=error)
            try:
                notify(engine, job, error)
            except Exception as exc:
                logger.warning(
                    "Job notification unavailable", extra={"error_type": type(exc).__name__}
                )
        finally:
            unlock(connection, job)
        return True


def main():
    load_dotenv(ROOT / ".env")
    configure_logging(os.getenv("LOG_LEVEL", "INFO"))
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    engine = make_engine()
    heartbeat_setting = os.getenv("CODEPULSE_WORKER_HEARTBEAT")
    heartbeat = Path(heartbeat_setting) if heartbeat_setting else None
    if heartbeat is not None:
        heartbeat.unlink(missing_ok=True)
    logger.info("Worker started")
    try:
        while not stop.is_set():
            try:
                handled = work_automation(engine)
                processed = work_once(engine) or handled
                if heartbeat is not None:
                    mark(heartbeat)
                if processed:
                    continue
            except Exception as exc:
                logger.warning("Job worker unavailable", extra={"error_type": type(exc).__name__})
            stop.wait(1)
    finally:
        engine.dispose()
        logger.info("Worker stopped")


if __name__ == "__main__":
    main()
