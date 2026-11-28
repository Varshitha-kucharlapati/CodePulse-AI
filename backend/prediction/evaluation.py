from time import perf_counter_ns

import numpy as np
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

from backend.prediction.runtime import probability


def metrics(y, scores, threshold):
    y, scores = np.asarray(y), np.asarray(scores)
    predictions = scores >= threshold
    buckets = np.minimum((scores * 8).astype(int), 7)
    curve = []
    for index in range(8):
        subset = buckets == index
        if subset.any():
            mean = float(scores[subset].mean())
            actual = float(y[subset].mean())
            curve.append(
                {
                    "bin": index,
                    "count": int(subset.sum()),
                    "mean_probability": mean,
                    "observed_rate": actual,
                }
            )
    return {
        "rows": len(y),
        "positives": int(y.sum()),
        "threshold": float(threshold),
        "precision": float(precision_score(y, predictions, zero_division=0)),
        "recall": float(recall_score(y, predictions, zero_division=0)),
        "f1": float(f1_score(y, predictions, zero_division=0)),
        "pr_auc_ap": float(average_precision_score(y, scores)) if y.any() else None,
        "roc_auc": float(roc_auc_score(y, scores)) if len(set(y)) == 2 else None,
        "confusion_matrix": confusion_matrix(y, predictions, labels=[0, 1]).tolist(),
        "brier": float(brier_score_loss(y, scores)),
        "calibration": curve,
        "ece": sum(
            item["count"] * abs(item["observed_rate"] - item["mean_probability"]) for item in curve
        )
        / len(y),
    }


def latency(candidate, prevalence, preprocessor, rows):
    family, estimator, calibration = (
        candidate[key] for key in ("family", "estimator", "calibration")
    )

    def predict(row):
        return probability(family, estimator, prevalence, calibration, preprocessor, row)

    predict(rows[0])
    times = []
    for index in range(60):
        start = perf_counter_ns()
        predict(rows[index % len(rows)])
        times.append((perf_counter_ns() - start) / 1_000_000)
    return {
        "p50_ms": float(np.percentile(times, 50)),
        "p95_ms": float(np.percentile(times, 95)),
        "sample_size": len(times),
    }
