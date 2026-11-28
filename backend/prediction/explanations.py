"""Local model decompositions and cohort-level feature importance."""

from math import exp, fsum, isclose, sqrt
from statistics import fmean

import numpy as np
from xgboost import DMatrix

from backend.features.preprocessing import transform
from backend.features.schema import SCHEMA
from backend.prediction.runtime import calibrated

BUILD_COUNT = "prior_builds_30d"
BUILD_RATE = "prior_build_failure_rate_30d"


def sigmoid(value):
    return exp(-np.logaddexp(0, -value))


def tree_path(estimator, values):
    tree = estimator.tree_
    counts = tree.value[:, 0]
    rates = counts[:, 1] / counts.sum(axis=1)
    contributions = np.zeros(len(values))
    parent = 0
    while tree.children_left[parent] != tree.children_right[parent]:
        feature = tree.feature[parent]
        next_node = (
            tree.children_left[parent]
            if values[feature] <= tree.threshold[parent]
            else tree.children_right[parent]
        )
        contributions[feature] += rates[next_node] - rates[parent]
        parent = next_node
    return float(rates[0]), contributions


def decompose(model, row):
    family = model.metadata["family"]
    estimator = model.estimator
    encoded = transform(row, model.preprocessor)["values"]
    names = model.preprocessor["feature_names"]
    scale = "raw_probability"
    if family == "xgboost":
        method, scale = "tree_shap", "raw_log_odds"
        data = DMatrix(np.asarray([encoded], dtype=np.float32), nthread=1)
        weights = estimator.get_booster().predict(data, pred_contribs=True, approx_contribs=False)
        base, values = float(weights[0, -1]), weights[0, :-1]
    elif family == "logistic":
        method, scale = "linear_shap_zero_reference", "raw_log_odds"
        base = float(estimator.intercept_[0])
        values = estimator.coef_[0] * np.asarray(encoded)
    elif family in {"decision_tree", "random_forest"}:
        method = "tree_path_probability"
        trees = [estimator] if family == "decision_tree" else estimator.estimators_
        paths = [tree_path(tree, np.asarray(encoded, dtype=np.float32)) for tree in trees]
        base = fmean(path[0] for path in paths)
        values = np.mean([path[1] for path in paths], axis=0)
    else:
        method = "baseline_rule"
        base = model.metadata["prevalence"]
        values = np.zeros(len(names))
        observed = row["features"][BUILD_RATE]
        if family == "historical" and observed is not None:
            values[names.index(BUILD_RATE)] = observed - base

    grouped = dict.fromkeys(row["features"], 0.0)
    components = []
    for name, contribution in zip(names, values, strict=True):
        feature = name.removesuffix("__missing").split("=", 1)[0]
        value = float(contribution)
        grouped[feature] += value
        if abs(value) > 1e-10:
            components.append({"column": name, "feature": feature, "contribution": value})
    return method, scale, base, grouped, components


def local(model, row, prediction, history):
    method, scale, base, grouped, components = decompose(model, row)
    output = base + fsum(grouped.values())
    raw_probability = sigmoid(output) if scale == "raw_log_odds" else output
    rebuilt = calibrated(raw_probability, model.metadata["calibration"])
    if not isclose(rebuilt, prediction["failure_probability"], rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("Local attribution does not reconcile with model output")
    factors = [
        {
            "feature": key,
            "value": row["features"][key],
            "kind": SCHEMA[row["level"]][key],
            "available_at": row["feature_available_at"][key],
            "contribution": value,
        }
        for key, value in sorted(grouped.items(), key=lambda item: (-abs(item[1]), item[0]))
        if abs(value) > 1e-10
    ]
    count = row["features"][BUILD_COUNT] or 0
    rate = row["features"][BUILD_RATE]
    validation = model.metadata.get("validation", {})
    warnings = ["experimental_model", "prediction_interval_unavailable"]
    if count < 10:
        warnings.append("limited_build_history")
    if abs(prediction["failure_probability"] - prediction["threshold"]) <= 0.03:
        warnings.append("near_decision_threshold")
    if any(factor["value"] is None for factor in factors):
        warnings.append("missing_inputs_influence_score")
    if validation.get("ece", 0) >= 0.1:
        warnings.append("validation_calibration_error")
    historical_interval = None
    if count and rate is not None:
        z2 = 1.96**2
        center = (rate + z2 / (2 * count)) / (1 + z2 / count)
        radius = 1.96 * sqrt(rate * (1 - rate) / count + z2 / (4 * count**2)) / (1 + z2 / count)
        historical_interval = [max(0, center - radius), min(1, center + radius)]
    actions = []
    if any(f["feature"] in {BUILD_RATE, BUILD_COUNT} and f["contribution"] > 0 for f in factors):
        if rate:
            actions.append("Review prior failed workflow attempts for recurring jobs or errors.")
    if count < 10 or any(factor["value"] is None for factor in factors):
        actions.append(
            "Sync additional verified CI history and run the standard checks for this commit."
        )
    else:
        actions.append("Run the standard CI checks for this commit before making a merge decision.")
    return {
        "method": method,
        "scale": scale,
        "baseline": base,
        "raw_output": output,
        "raw_probability": raw_probability,
        "calibration": model.metadata["calibration"],
        "factors": factors,
        "components": components,
        "major_factors": [factor["feature"] for factor in factors[:5]],
        "history": {
            "window_days": 30,
            "build_count": count,
            "failure_count": sum(r["value"] for r in history),
            "failure_rate": rate,
            "latest_available_at": row["feature_available_at"][BUILD_COUNT],
            "recent_attempts": [
                {
                    "run_attempt": r["id"],
                    "commit_sha": r["sha"],
                    "outcome": "failure" if r["value"] else "success",
                    "available_at": r["available_at"],
                }
                for r in sorted(history, key=lambda r: r["available_at"], reverse=True)[:5]
            ],
        },
        "uncertainty": {
            "warnings": warnings,
            "prediction_interval": None,
            "historical_rate_wilson_95_interval": historical_interval,
            "validation_rows": validation.get("rows"),
            "validation_ece": validation.get("ece"),
            "distance_to_threshold": abs(
                prediction["failure_probability"] - prediction["threshold"]
            ),
        },
        "recommended_actions": actions,
    }


def global_importance(model, rows):
    items = [decompose(model, row) for row in rows]
    method, scale = items[0][:2]
    importance = [
        {"feature": key, "mean_absolute_contribution": fmean(abs(item[3][key]) for item in items)}
        for key in items[0][3]
    ]
    return {
        "model_version": model.metadata["model_version"],
        "method": method,
        "scale": scale,
        "cohort": "cross_repository_training",
        "sample_count": len(items),
        "features": sorted(
            importance, key=lambda item: (-item["mean_absolute_contribution"], item["feature"])
        ),
    }
