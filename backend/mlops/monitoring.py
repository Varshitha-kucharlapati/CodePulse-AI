from datetime import UTC, datetime, timedelta
from statistics import fmean

import numpy as np
from sqlalchemy import func, select, true

from backend.database.models import CIBuild, FeatureSnapshot, ModelVersion, RiskPrediction
from backend.features.schema import instant
from backend.mlops.deployment import LOAD_ERRORS, bundle
from backend.mlops.reference import FEATURE_BINS, SCORE_BINS, histogram, stability_index
from backend.prediction.evaluation import metrics
from backend.prediction.runtime import TASK

MAX_EVENTS = 5000
DRIFT_MIN = 30
OUTCOME_WINDOW = timedelta(days=7)


def observed_rows(session, model_id, start, now):
    score = RiskPrediction
    snapshot = FeatureSnapshot
    ci = CIBuild
    predictions = (
        select(
            score.id,
            score.repository_id,
            score.commit_sha,
            score.risk_score,
            score.created_at.label("logged_at"),
            score.inference_ms,
            score.decision_threshold,
            score.inference_source,
            snapshot.captured_at,
            snapshot.schema_version,
            snapshot.features,
        )
        .join(
            snapshot,
            (snapshot.id == score.feature_snapshot_id)
            & (snapshot.organization_id == score.organization_id)
            & (snapshot.repository_id == score.repository_id),
        )
        .where(
            score.organization_id == session.info["organization_id"],
            score.model_version_id == model_id,
            score.inference_source.is_not(None),
            score.created_at >= start,
            score.created_at <= now,
        )
        .order_by(score.created_at.desc(), score.id)
        .limit(MAX_EVENTS + 1)
        .subquery()
    )
    first_run = (
        select(
            ci.status, ci.conclusion, ci.started_at, ci.finished_at, ci.updated_at, ci.github_run
        )
        .where(
            ci.organization_id == session.info["organization_id"],
            ci.repository_id == predictions.c.repository_id,
            ci.commit_sha == predictions.c.commit_sha,
            ci.github_run["head_sha"].astext == predictions.c.commit_sha,
            ci.provider == "github_actions",
            ci.started_at > func.greatest(predictions.c.captured_at, predictions.c.logged_at),
            ci.started_at <= predictions.c.captured_at + OUTCOME_WINDOW,
            ci.started_at <= now,
        )
        .order_by(ci.started_at, ci.external_run_id, ci.attempt)
        .limit(1)
        .lateral()
    )
    return (
        session.execute(
            select(predictions, first_run)
            .outerjoin(first_run, true())
            .order_by(predictions.c.logged_at.desc(), predictions.c.id)
        )
        .mappings()
        .all()
    )


def completed(row, now):
    if row["status"] != "completed" or row["conclusion"] not in {"success", "failure"}:
        return False
    finished = row["finished_at"]
    if finished is None:
        try:
            finished = instant(row["github_run"].get("updated_at"))
        except (AttributeError, ValueError):
            return False
    return row["started_at"] <= finished <= now and row["updated_at"] <= now


def measured(rows, now):
    # Count the earliest monitored forecast once per repository and SHA for this model.
    distinct = {}
    for row in sorted(rows, key=lambda item: (item["captured_at"], item["id"])):
        distinct.setdefault((row["repository_id"], row["commit_sha"]), row)
    labeled = [row for row in distinct.values() if completed(row, now)]
    result = {
        "eligible_predictions": len(distinct),
        "verified_outcomes": len(labeled),
        "awaiting_or_unmatched": len(distinct) - len(labeled),
        "metrics": None,
        "status": "awaiting_verified_outcomes",
    }
    if labeled:
        threshold = labeled[0]["decision_threshold"]
        if any(row["decision_threshold"] != threshold for row in labeled):
            return result | {"status": "inconsistent_model_threshold"}
        outcomes = [int(row["conclusion"] == "failure") for row in labeled]
        result.update(
            status="measured" if len(set(outcomes)) == 2 else "single_outcome_class",
            metrics=metrics(outcomes, [row["risk_score"] for row in labeled], threshold),
        )
    return result


def drift(rows, model):
    baseline = None
    if model and model.registry_info:
        try:
            baseline = bundle(model)[1]
        except LOAD_ERRORS:
            pass
    results = []
    for feature, edges in FEATURE_BINS.items():
        expected = baseline["features"].get(feature) if baseline else None
        comparable = [
            row["features"]["features"].get(feature)
            for row in rows
            if baseline and row["schema_version"] == baseline["schema_version"]
        ]
        observed = histogram(comparable, edges)
        value = None
        if expected is None:
            status = "training_reference_unavailable"
        elif expected["edges"] != list(edges):
            status = "training_reference_incompatible"
        elif len(comparable) < DRIFT_MIN:
            status = "insufficient_samples"
        else:
            value = stability_index(observed, expected["counts"])
            status = "drift_detected" if value >= 0.25 else "within_threshold"
        results.append(
            {
                "feature": feature,
                "sample_count": len(comparable),
                "status": status,
                "psi": value,
                "observed": observed if expected else None,
                "reference": expected["counts"] if expected else None,
                "edges": list(edges),
            }
        )
    return results


def dashboard(session, days, model_id=None):
    now = datetime.now(UTC)
    start = now - timedelta(days=days)
    scope = select(ModelVersion).where(
        ModelVersion.organization_id == session.info["organization_id"],
        ModelVersion.model_name == TASK,
    )
    if model_id is None:
        score = RiskPrediction
        newest = session.scalar(
            select(score.model_version_id)
            .where(
                score.organization_id == session.info["organization_id"],
                score.inference_source.is_not(None),
                score.created_at >= start,
            )
            .order_by(score.created_at.desc(), score.id)
            .limit(1)
        )
        model = session.scalar(scope.where(ModelVersion.id == newest)) if newest else None
    else:
        model = session.scalar(scope.where(ModelVersion.id == model_id))
        if model is None:
            return None
    rows = observed_rows(session, model.id, start, now) if model else []
    capped = len(rows) > MAX_EVENTS
    rows = rows[:MAX_EVENTS]
    times = [row["inference_ms"] for row in rows if row["inference_ms"] is not None]
    scores = [row["risk_score"] for row in rows]
    return {
        "start": start,
        "as_of": now,
        "capped": capped,
        "model_version": model.version if model else None,
        "model_id": model.id if model else None,
        "schema_version": model.registry_info["feature_schema_version"]
        if model and model.registry_info
        else (rows[0]["schema_version"] if rows else None),
        "prediction_statistics": {
            "count": len(scores),
            "mean_probability": fmean(scores) if scores else None,
            "distribution": histogram(scores, SCORE_BINS)[:-1],
            "latency_samples": len(times),
            "latency_p50_ms": float(np.percentile(times, 50)) if times else None,
            "latency_p95_ms": float(np.percentile(times, 95)) if times else None,
            "sources": {
                source: sum(row["inference_source"] == source for row in rows)
                for source in ("api", "github")
            },
        },
        "feature_drift": drift(rows, model),
        "verified_performance": measured(rows, now),
    }
