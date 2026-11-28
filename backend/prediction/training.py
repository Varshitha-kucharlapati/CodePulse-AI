import argparse
import hashlib
import json
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path

import numpy as np
import skops.io
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score
from sklearn.model_selection import ParameterGrid
from sklearn.tree import DecisionTreeClassifier
from threadpoolctl import threadpool_limits
from xgboost import XGBClassifier

from backend.features import build_features, fit_preprocessor, transform
from backend.features.schema import COMMIT, VERSION, instant
from backend.prediction.evaluation import latency, metrics
from backend.prediction.explanations import global_importance
from backend.prediction.reporting import markdown
from backend.prediction.runtime import (
    ARTIFACT_FORMAT,
    MIN_HISTORY,
    TASK,
    Model,
    calibrated,
    digest,
    eligible,
    model_filename,
    raw_scores,
    versions,
)

ROOT = Path(__file__).resolve().parents[2]
PLANS = ("chronological", "cross_repository")
ORDER = ("majority", "historical", "logistic", "decision_tree", "random_forest", "xgboost")
IDENTITY = {"kind": "identity"}


def read_lines(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def write_json(path, data):
    path.write_text(
        json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def prepare(dataset):
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    for name in ("ci.jsonl", *(f"ci.{plan}.jsonl" for plan in PLANS)):
        if digest(dataset / name) != manifest["outputs"][name]:
            raise ValueError(f"Dataset checksum failed for {name}")
    records = [row for row in read_lines(dataset / "ci.jsonl") if row["source"] == "github_actions"]
    histories = defaultdict(list)
    for row in records:
        if type(row["target"]) is not int or row["target"] not in (0, 1):
            raise ValueError("Invalid CI training label")
        histories[row["repository"]].append(
            {
                "id": row["source_record"],
                "repository": row["repository"],
                "sha": row["sha"],
                "occurred_at": row["prediction_at"],
                "available_at": row["available_at"],
                "value": row["target"],
                "kind": "build",
            }
        )
    features = {}
    for row in records:
        evidence = {key: row[key] for key in ("id", "repository", "sha", "prediction_at")}
        evidence["history"] = histories[row["repository"]]
        features[row["id"]] = build_features(evidence)["commit"]
    return {row["id"]: row for row in records}, features


def plan_rows(dataset, plan, records, features):
    splits = read_lines(dataset / f"ci.{plan}.jsonl")
    if len({row["id"] for row in splits}) != len(splits) or not records.keys() <= {
        row["id"] for row in splits
    }:
        raise ValueError("Dataset split identity mismatch")
    folds, coverage = defaultdict(list), defaultdict(Counter)
    occupied, repos = {}, {}
    for row in splits:
        identity, fold = row["id"], row["fold"]
        if identity not in records or fold == "excluded":
            continue
        if fold not in {"train", "validation", "test"}:
            raise ValueError("Invalid data split")
        record = records[identity]
        if occupied.setdefault(row["group_sha"], fold) != fold:
            raise ValueError("Commit leakage across folds")
        if plan == "cross_repository" and repos.setdefault(record["repository"], fold) != fold:
            raise ValueError("Repository overlap")
        coverage[fold]["total"] += 1
        if eligible(features[identity]):
            coverage[fold]["eligible"] += 1
            folds[fold].append(record | {"group": row["group_sha"]})
    for fold in ("train", "validation", "test"):
        folds[fold].sort(key=lambda row: (instant(row["prediction_at"]), row["id"]))
        if not folds[fold]:
            raise ValueError(f"No eligible rows in {plan}/{fold}")
    for prior, following in (("train", "validation"), ("validation", "test")):
        if max(instant(row["available_at"]) for row in folds[prior]) >= instant(
            folds[following][0]["prediction_at"]
        ):
            raise ValueError("Split labels were not available before the following fold")
    return folds, {
        name: dict(value) | {"abstained": value["total"] - value["eligible"]}
        for name, value in coverage.items()
    }


def validation_stages(rows, fractions):
    first, second = (instant(rows[int(len(rows) * ratio)]["prediction_at"]) for ratio in fractions)
    if first >= second:
        raise ValueError("Insufficient distinct validation timestamps")
    staged = defaultdict(list)
    for row in rows:
        at = instant(row["prediction_at"])
        stage = "tune" if at < first else "calibrate" if at < second else "select"
        staged[row["group"]].append((row, stage))
    stations = defaultdict(list)
    for group in staged.values():
        if len({stage for _, stage in group}) != 1:
            continue
        for row, stage in group:
            stop = first if stage == "tune" else second if stage == "calibrate" else None
            if stop is None or instant(row["available_at"]) < stop:
                stations[stage].append(row)
    for stage in ("tune", "calibrate", "select"):
        if len({row["target"] for row in stations[stage]}) < 2:
            raise ValueError(f"Validation stage {stage} lacks both labels")
    return stations


def matrix(rows, features, preprocessor):
    values = [features[row["id"]] for row in rows]
    x = np.asarray([transform(row, preprocessor)["values"] for row in values])
    y = np.asarray([row["target"] for row in rows])
    return x, y, values


def estimator(name, options, seed, positives, negatives):
    if name == "logistic":
        return LogisticRegression(
            **options, class_weight="balanced", random_state=seed, max_iter=1000
        )
    if name == "decision_tree":
        return DecisionTreeClassifier(**options, class_weight="balanced", random_state=seed)
    if name == "random_forest":
        return RandomForestClassifier(
            **options, class_weight="balanced", random_state=seed, n_jobs=1
        )
    return XGBClassifier(
        **options,
        scale_pos_weight=negatives / positives,
        random_state=seed,
        n_jobs=1,
        tree_method="hist",
        eval_metric="logloss",
        verbosity=0,
    )


def fit_calibration(raw, y):
    """Fit an unweighted sigmoid only on the isolated calibration slice."""
    model = LogisticRegression(C=10, max_iter=500).fit(np.asarray(raw).reshape(-1, 1), y)
    coefficient = float(model.coef_[0, 0])
    if coefficient < 0:
        rate = float(np.mean(y))
        return {"kind": "sigmoid", "slope": 0.0, "intercept": float(np.log(rate / (1 - rate)))}
    return {"kind": "sigmoid", "slope": coefficient, "intercept": float(model.intercept_[0])}


def threshold_for(y, probabilities):
    scores = np.asarray(probabilities)
    return max(
        sorted(set(probabilities) | {0.5}),
        key=lambda limit: (f1_score(y, scores >= limit, zero_division=0), limit),
    )


def score(candidate, prevalence, data):
    x, _, rows = data
    return [
        calibrated(value, candidate["calibration"])
        for value in raw_scores(candidate["family"], candidate["estimator"], prevalence, x, rows)
    ]


def deployment_cost(item):
    settings = item["parameters"]
    return settings.get("n_estimators", 1) * settings.get("max_depth", 1)


def choose(candidates, config):
    practical = [
        item
        for item in candidates
        if deployment_cost(item) <= config["selection"]["tree_depth_budget"]
    ]
    if not practical:
        raise ValueError("No candidate meets the inference complexity budget")
    max_ap = max(item["validation"]["pr_auc_ap"] for item in practical)
    near = [
        item
        for item in practical
        if item["validation"]["pr_auc_ap"] >= max_ap - config["selection"]["ap_tolerance"]
    ]
    min_brier = min(item["validation"]["brier"] for item in near)
    return min(
        (
            item
            for item in near
            if item["validation"]["brier"] <= min_brier + config["selection"]["brier_tolerance"]
        ),
        key=lambda item: (deployment_cost(item), ORDER.index(item["family"])),
    )


def select_models(train, validation, features, config):
    """This function receives no test fold."""
    stages = validation_stages(validation, config["validation_fractions"])
    train_features = [features[row["id"]] for row in train]
    preprocessor = fit_preprocessor(train_features, {row["id"]: "train" for row in train})
    x, y, _ = matrix(train, features, preprocessor)
    positive = int(y.sum())
    negative = len(y) - positive
    if not positive or not negative:
        raise ValueError("Both training labels are required")
    prevalence = positive / len(y)
    tuning = matrix(stages["tune"], features, preprocessor)
    calibration = matrix(stages["calibrate"], features, preprocessor)
    selection = matrix(stages["select"], features, preprocessor)
    candidates = []
    for name in ORDER:
        candidate = {
            "family": name,
            "estimator": None,
            "parameters": {},
            "calibration": IDENTITY,
            "grid_scores": [],
        }
        if name in config["grids"]:
            best = -1
            for settings in ParameterGrid(config["grids"][name]):
                fitted = estimator(name, settings, config["seed"], positive, negative).fit(x, y)
                raw = raw_scores(name, fitted, prevalence, tuning[0], tuning[2])
                ap = float(average_precision_score(tuning[1], raw))
                candidate["grid_scores"].append({"parameters": settings, "tuning_ap": ap})
                if ap > best:
                    best = ap
                    candidate.update(estimator=fitted, parameters=settings)
            raw = raw_scores(
                name, candidate["estimator"], prevalence, calibration[0], calibration[2]
            )
            candidate["calibration"] = fit_calibration(raw, calibration[1])
        selected_scores = score(candidate, prevalence, selection)
        threshold = 0.5 if name == "majority" else threshold_for(selection[1], selected_scores)
        candidate["threshold"] = float(threshold)
        candidate["deployment_cost"] = deployment_cost(candidate)
        candidate["validation"] = metrics(selection[1], selected_scores, threshold)
        candidate["validation_latency"] = latency(candidate, prevalence, preprocessor, selection[2])
        candidates.append(candidate)
    return {
        "selected": choose(candidates, config),
        "training_features": train_features,
        "candidates": candidates,
        "preprocessor": preprocessor,
        "prevalence": prevalence,
        "stages": {
            name: {"rows": len(rows), "positives": sum(row["target"] for row in rows)}
            for name, rows in stages.items()
        },
        "training": {"rows": len(train), "positives": positive, "negatives": negative},
    }


def publish(path, experiment, config, dataset):
    path.mkdir(parents=True, exist_ok=True)
    selected = experiment["selected"]
    write_json(path / "preprocessing.json", experiment["preprocessor"])
    write_json(
        path / "feature-schema.json", {"version": VERSION, "level": "commit", "features": COMMIT}
    )
    write_json(
        path / "training-config.json",
        config | {"dataset_manifest_sha256": digest(dataset / "manifest.json")},
    )
    filename = model_filename(selected["family"])
    for obsolete in {"model.joblib", "model.json", "model.skops"} - {filename}:
        (path / obsolete).unlink(missing_ok=True)
    if selected["family"] == "xgboost":
        selected["estimator"].save_model(path / filename)
    elif filename == "model.skops":
        skops.io.dump(selected["estimator"], path / filename)
    else:
        write_json(path / filename, {})
    checksums = {
        name: digest(path / name)
        for name in ("preprocessing.json", "feature-schema.json", "training-config.json", filename)
    }
    version_input = {
        "files": checksums,
        "family": selected["family"],
        "threshold": selected["threshold"],
        "calibration": selected["calibration"],
        "prevalence": experiment["prevalence"],
    }
    fingerprint = hashlib.sha256(json.dumps(version_input, sort_keys=True).encode()).hexdigest()[
        :16
    ]
    metadata = {
        "model_version": f"ci-{fingerprint}",
        "format": ARTIFACT_FORMAT,
        "task": TASK,
        "schema_version": VERSION,
        "family": selected["family"],
        "parameters": selected["parameters"],
        "threshold": selected["threshold"],
        "calibration": selected["calibration"],
        "prevalence": experiment["prevalence"],
        "min_history": MIN_HISTORY,
        "versions": versions(),
        "sha256": checksums,
        "selected_from": "cross_repository_validation",
        "training": experiment["training"],
        "validation": selected["validation"],
    }
    importance_path = path / "global-importance.json"
    if filename == "model.skops":
        metadata["skops_version"] = version("skops")
    write_json(
        importance_path,
        global_importance(
            Model(metadata, experiment["preprocessor"], selected["estimator"]),
            experiment["training_features"],
        ),
    )
    metadata["global_importance_sha256"] = digest(importance_path)
    write_json(path / "metadata.json", metadata)
    return metadata


def analyze_test(experiment, test, features):
    data = matrix(test, features, experiment["preprocessor"])
    results = {}
    for candidate in experiment["candidates"]:
        result = {key: value for key, value in candidate.items() if key != "estimator"}
        result["test"] = metrics(
            data[1], score(candidate, experiment["prevalence"], data), candidate["threshold"]
        )
        result["test_latency"] = latency(
            candidate, experiment["prevalence"], experiment["preprocessor"], data[2]
        )
        results[candidate["family"]] = result
    return results


def run_training(dataset, config, artifact, report, *, monitoring_reference=False):
    records, features = prepare(dataset)
    partitions = {plan: plan_rows(dataset, plan, records, features) for plan in PLANS}
    with threadpool_limits(limits=1):
        selected = {
            plan: select_models(folds["train"], folds["validation"], features, config)
            for plan, (folds, _) in partitions.items()
        }
        metadata = publish(artifact, selected["cross_repository"], config, dataset)
        if monitoring_reference:
            from backend.mlops.reference import reference

            rows = selected["cross_repository"]["training_features"]
            write_json(artifact / "training-reference.json", reference(rows, VERSION))
        # All choices and the deployable artifact are frozen before evaluating either test fold.
        results = {}
        for plan, (folds, coverage) in partitions.items():
            experiment = selected[plan]
            results[plan] = {
                "selected": experiment["selected"]["family"],
                "coverage": coverage,
                "training": experiment["training"],
                "validation_stages": experiment["stages"],
                "repositories": {
                    name: sorted({row["repository"] for row in rows})
                    for name, rows in folds.items()
                },
                "models": analyze_test(experiment, folds["test"], features),
            }
    output = {"task": TASK, "deployment": metadata, "plans": results}
    report.mkdir(parents=True, exist_ok=True)
    write_json(report / "ci-evaluation.json", output)
    (report / "ci-evaluation.md").write_text(markdown(output), encoding="utf-8", newline="\n")
    print(f"Published {metadata['model_version']} ({metadata['family']})")
    return output


def main():
    parser = argparse.ArgumentParser(description="Train and evaluate CodePulse CI risk models")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data-processing/reference")
    parser.add_argument("--config", type=Path, default=ROOT / "machine-learning/ci-training.json")
    parser.add_argument("--artifact", type=Path, default=ROOT / "backend/prediction/artifacts")
    parser.add_argument("--report", type=Path, default=ROOT / "machine-learning")
    parser.add_argument("--monitoring-reference", action="store_true")
    args = parser.parse_args()
    run_training(
        args.dataset,
        json.loads(args.config.read_text(encoding="utf-8")),
        args.artifact,
        args.report,
        monitoring_reference=args.monitoring_reference,
    )


if __name__ == "__main__":
    main()
