"""Record controlled training in MLflow using only operator-supplied data and configuration."""

import hashlib
import json
import os
from contextlib import suppress
from pathlib import Path

from backend.prediction.runtime import digest, load_model
from backend.prediction.training import run_training, write_json

ROOT = Path(__file__).resolve().parents[2]


def validation_report(report):
    """Use only the disjoint held-out cohort for the exact deployable estimator."""
    cohort = report["plans"]["cross_repository"]
    data = cohort["models"][report["deployment"]["family"]]["test"]
    rows, positives = data["rows"], data["positives"]
    prevalence = positives / rows if rows else 0
    rules = {
        "at_least_30_attempts_and_five_per_class": rows >= 30
        and min(positives, rows - positives) >= 5,
        "average_precision_above_prevalence": data["pr_auc_ap"] is not None
        and data["pr_auc_ap"] > prevalence,
        "brier_at_or_below_prevalence_baseline": data["brier"] <= prevalence * (1 - prevalence),
        "recall_at_least_10_percent": data["recall"] >= 0.10,
    }
    return {
        "policy": "ci-cross-repository-v1",
        "eligible": all(rules.values()),
        "rules": rules,
        "metrics": data,
        "prevalence_brier": prevalence * (1 - prevalence),
    }


def training_source():
    files = {
        file.relative_to(ROOT).as_posix(): digest(file)
        for name in ("features", "prediction", "mlops")
        for file in sorted((ROOT / "backend" / name).glob("*.py"))
    }
    files["backend/requirements.txt"] = digest(ROOT / "backend/requirements.txt")
    lock = ROOT / "backend/mlflow-requirements.txt"
    if lock.exists():
        files["backend/mlflow-requirements.txt"] = digest(lock)
    return files


def numeric_metrics(prefix, values):
    for name, value in values.items():
        if type(value) in (int, float):
            yield f"{prefix}.{name}", value
        elif isinstance(value, dict):
            yield from numeric_metrics(f"{prefix}.{name}", value)


def tracked_training(dataset, config_file, output, organization, job):
    from mlflow.entities import Dataset, DatasetInput, InputTag, Metric, Param
    from mlflow.exceptions import MlflowException
    from mlflow.tracking import MlflowClient

    # The SDK prints emoji and the tracking URL before updating an HTTP run.
    # Keep that output out of worker logs and support non-UTF-8 Windows terminals.
    os.environ.setdefault("MLFLOW_SUPPRESS_PRINTING_URL_TO_STDOUT", "true")
    uri = os.environ["MLFLOW_TRACKING_URI"]
    client = MlflowClient(tracking_uri=uri, registry_uri=uri)
    name = f"codepulse-ci-{organization}"
    experiment = client.get_experiment_by_name(name)
    experiment_id = experiment.experiment_id if experiment else client.create_experiment(name)
    run = client.create_run(
        experiment_id, run_name=f"ci-retrain-{job}", tags={"codepulse.job": str(job)}
    )
    run_id = run.info.run_id
    try:
        manifest = digest(dataset / "manifest.json")
        source = training_source()
        source_hash = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        config = json.loads(config_file.read_text(encoding="utf-8"))
        client.log_batch(
            run_id,
            params=[
                Param("seed", str(config["seed"])),
                Param("dataset_manifest_sha256", manifest),
                Param("training_config_sha256", digest(config_file)),
                Param("training_source_sha256", source_hash),
            ],
        )
        client.log_inputs(
            run_id,
            [
                DatasetInput(
                    Dataset(
                        "codepulse-ci",
                        manifest[:32],
                        "codepulse_manifest",
                        f"sha256:{manifest}",
                        None,
                        None,
                    ),
                    [InputTag("mlflow.data.context", "training_and_heldout_evaluation")],
                )
            ],
        )
        artifact = output / "model"
        report = run_training(dataset, config, artifact, output, monitoring_reference=True)
        candidate = load_model(artifact)
        validation = validation_report(report)
        metadata = candidate.metadata
        write_json(output / "training-source.json", source)
        write_json(output / "promotion-validation.json", validation)
        client.log_batch(
            run_id,
            params=[
                Param("model_family", metadata["family"]),
                Param("codepulse_model_version", metadata["model_version"]),
                Param("feature_schema_version", metadata["schema_version"]),
                Param("decision_threshold", str(metadata["threshold"])),
                *(
                    Param(f"model.{key}", str(value))
                    for key, value in metadata["parameters"].items()
                ),
            ],
        )
        for plan, cohort in report["plans"].items():
            for family, estimator in cohort["models"].items():
                params = [
                    Param(f"{plan}.{family}.{key}", str(value))
                    for key, value in estimator["parameters"].items()
                ]
                measured = dict(
                    numeric_metrics(
                        f"{plan}.{family}",
                        {key: estimator[key] for key in ("validation", "test", "test_latency")},
                    )
                )
                timestamp = run.info.start_time
                client.log_batch(
                    run_id,
                    params=params,
                    metrics=[Metric(key, value, timestamp, 0) for key, value in measured.items()],
                )
        client.log_artifacts(run_id, str(artifact), "bundle")
        client.log_artifact(run_id, str(dataset / "manifest.json"), "reproduction")
        client.log_artifact(run_id, str(config_file), "reproduction")
        client.log_artifact(run_id, str(ROOT / "backend/requirements.txt"), "reproduction")
        lock = ROOT / "backend/mlflow-requirements.txt"
        if lock.exists():
            client.log_artifact(run_id, str(lock), "reproduction")
        for file in (
            "ci-evaluation.json",
            "ci-evaluation.md",
            "training-source.json",
            "promotion-validation.json",
        ):
            client.log_artifact(run_id, str(output / file), "reproduction")
        try:
            client.create_registered_model(name)
        except MlflowException as error:
            if error.error_code != "RESOURCE_ALREADY_EXISTS":
                raise
        tag = {"codepulse.version": metadata["model_version"]}
        registered = next(
            (
                version
                for version in client.search_model_versions(f"name = '{name}'")
                if version.tags.get("codepulse.version") == metadata["model_version"]
            ),
            None,
        )
        if registered is None:
            registered = client.create_model_version(
                name,
                run.info.artifact_uri.rstrip("/") + "/bundle",
                run_id,
                tags=tag,
            )
        client.set_tag(run_id, "codepulse.promotion_eligible", str(validation["eligible"]).lower())
        client.set_terminated(run_id, "FINISHED")
    except Exception:
        with suppress(Exception):
            client.set_terminated(run_id, "FAILED")
        raise
    return (
        candidate,
        report,
        {
            "job_id": str(job),
            "run_id": run_id,
            "registered_model": name,
            "registered_version": registered.version,
            "dataset_manifest_sha256": manifest,
            "training_source_sha256": source_hash,
            "feature_schema_version": metadata["schema_version"],
            "metadata_sha256": digest(artifact / "metadata.json"),
            "reference_sha256": digest(artifact / "training-reference.json"),
            "validation": validation,
        },
    )
