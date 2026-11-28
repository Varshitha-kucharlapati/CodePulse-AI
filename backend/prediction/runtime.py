import hashlib
import json
import os
from dataclasses import dataclass
from importlib.metadata import version
from math import exp, isfinite
from pathlib import Path

import skops.io
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.tree import DecisionTreeClassifier
from xgboost import XGBClassifier

from backend.features.preprocessing import transform, validate_artifact
from backend.features.schema import COMMIT, VERSION

TASK = "ci_build_failure"
MIN_HISTORY = 1
FAMILIES = {"majority", "historical", "logistic", "decision_tree", "random_forest", "xgboost"}
ARTIFACT_FORMAT = 1
DEFAULT_PATH = Path(__file__).with_name("artifacts")
SKLEARN_FAMILIES = {
    "logistic": LogisticRegression,
    "decision_tree": DecisionTreeClassifier,
    "random_forest": RandomForestClassifier,
}


def eligible(row):
    return (row["features"]["prior_builds_30d"] or 0) >= MIN_HISTORY


def raw_scores(family, estimator, prevalence, matrix, rows):
    if family == "majority":
        return [prevalence] * len(rows)
    if family == "historical":
        return [
            prevalence
            if row["features"]["prior_build_failure_rate_30d"] is None
            else row["features"]["prior_build_failure_rate_30d"]
            for row in rows
        ]
    return [float(value) for value in estimator.predict_proba(matrix)[:, 1]]


def calibrated(value, calibration):
    if calibration["kind"] == "identity":
        return value
    z = max(-700.0, min(700.0, calibration["intercept"] + value * calibration["slope"]))
    return 1 / (1 + exp(-z))


def probability(family, estimator, prevalence, calibration, preprocessor, row):
    data = transform(row, preprocessor)["values"]
    raw = raw_scores(family, estimator, prevalence, [data], [row])[0]
    result = calibrated(raw, calibration)
    if not isfinite(result) or not 0 <= result <= 1:
        raise ValueError("Invalid model probability")
    return result


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def versions():
    names = ("numpy", "scipy", "scikit-learn", "xgboost-cpu", "joblib", "threadpoolctl")
    return {name: version(name) for name in names}


@dataclass(frozen=True)
class Model:
    metadata: dict
    preprocessor: dict
    estimator: object
    global_importance: dict | None = None

    def predict(self, row):
        value = probability(
            self.metadata["family"],
            self.estimator,
            self.metadata["prevalence"],
            self.metadata["calibration"],
            self.preprocessor,
            row,
        )
        return {
            "status": "ok",
            "evaluation_scope": "experimental",
            "task": TASK,
            "model_version": self.metadata["model_version"],
            "schema_version": VERSION,
            "failure_probability": value,
            "threshold": self.metadata["threshold"],
            "prediction": "failure" if value >= self.metadata["threshold"] else "pass",
        }


def model_filename(family):
    return "model.skops" if family in SKLEARN_FAMILIES else "model.json"


def artifact_file(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid model artifact file")
    return path


def load_model(path=None):
    override = os.getenv("CODEPULSE_MODEL_DIRECTORY") if path is None else None
    path = Path(path or override or DEFAULT_PATH)
    metadata_file = artifact_file(path / "metadata.json", 1024 * 1024)
    if override:
        expected = os.getenv("CODEPULSE_MODEL_METADATA_SHA256", "")
        if not expected or digest(metadata_file) != expected:
            raise ValueError("Configured model requires a matching trusted metadata checksum")
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    if (
        metadata["format"] != ARTIFACT_FORMAT
        or metadata["task"] != TASK
        or metadata["schema_version"] != VERSION
        or metadata["family"] not in FAMILIES
        or metadata["versions"] != versions()
        or metadata["min_history"] != MIN_HISTORY
    ):
        raise ValueError("Incompatible model artifact")
    filename = model_filename(metadata["family"])
    for name in (
        "preprocessing.json",
        "feature-schema.json",
        "training-config.json",
        filename,
    ):
        limit = 64 * 1024 * 1024 if name == filename else 1024 * 1024
        if digest(artifact_file(path / name, limit)) != metadata["sha256"][name]:
            raise ValueError("Model artifact checksum mismatch")
    schema = json.loads((path / "feature-schema.json").read_text(encoding="utf-8"))
    if schema != {"version": VERSION, "level": "commit", "features": COMMIT}:
        raise ValueError("Model feature schema mismatch")
    for key in ("threshold", "prevalence"):
        if type(metadata[key]) not in (float, int) or not 0 <= metadata[key] <= 1:
            raise ValueError("Invalid model threshold or prevalence")
    calibration = metadata["calibration"]
    if calibration["kind"] not in ("identity", "sigmoid") or (
        calibration["kind"] == "sigmoid"
        and (
            not isfinite(calibration["slope"])
            or calibration["slope"] < 0
            or not isfinite(calibration["intercept"])
        )
    ):
        raise ValueError("Invalid model calibration")
    preprocessor = json.loads((path / "preprocessing.json").read_text(encoding="utf-8"))
    validate_artifact(preprocessor)
    if preprocessor["level"] != "commit":
        raise ValueError("Model needs commit-level features")
    if metadata["family"] == "xgboost":
        estimator = XGBClassifier(n_jobs=1)
        estimator.load_model(path / filename)
        estimator.set_params(n_jobs=1)
    elif metadata["family"] in SKLEARN_FAMILIES:
        if metadata.get("skops_version") != version("skops"):
            raise ValueError("Incompatible scikit-learn artifact format")
        # Trees store native indices. Only configured or locally produced bundles
        # with independent integrity provenance may enter the production loader.
        trusted = [] if metadata["family"] == "logistic" else ["sklearn.tree._tree.Tree"]
        try:
            estimator = skops.io.load(path / filename, trusted=trusted)
        except Exception as error:
            raise ValueError("Unsafe or invalid scikit-learn artifact") from error
        if type(estimator) is not SKLEARN_FAMILIES[metadata["family"]]:
            raise ValueError("Unexpected estimator type")
    else:
        estimator = None
    importance = None
    importance_path = path / "global-importance.json"
    try:
        if metadata.get("global_importance_sha256") == digest(
            artifact_file(importance_path, 1048576)
        ):
            candidate = json.loads(importance_path.read_text(encoding="utf-8"))
            if candidate["model_version"] == metadata["model_version"]:
                importance = candidate
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return Model(metadata, preprocessor, estimator, importance)
