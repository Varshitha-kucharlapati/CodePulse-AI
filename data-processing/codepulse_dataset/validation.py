import math
from collections import defaultdict

from codepulse_dataset.io import repository, sha, utc

FEATURES = {
    "ci": {"prior_completed_30d": "count", "prior_failure_rate_30d": "rate"},
    "defect": {"first_parent_age_hours": "measure"},
    "test": {
        "prior_test_executions": "count",
        "prior_test_failure_rate": "rate",
        "prior_mean_duration_ms": "measure",
    },
}
BASE = {
    "id",
    "source",
    "source_record",
    "repository",
    "sha",
    "prediction_at",
    "available_at",
    "feature_observed_at",
    "features",
    "target",
    "provenance",
}
EXTRA = {"ci": set(), "defect": {"pair_id", "paired_sha"}, "test": {"test_id", "duration_ms"}}
SOURCES = {
    "ci": {"travistorrent", "github_actions", "controlled_pytest"},
    "defect": {"bugsinpy"},
    "test": {"controlled_pytest", "github_actions_junit"},
}


def validate(task, rows):
    ids = set()
    pairs = defaultdict(list)
    for row in rows:
        if set(row) != BASE | EXTRA[task] or set(row["features"]) != FEATURES[task].keys():
            raise ValueError(f"{task}: invalid schema or unapproved feature")
        if row["source"] not in SOURCES[task]:
            raise ValueError(f"{task}: unsupported or synthetic source")
        if any(type(row[key]) is not str or not row[key] for key in ("id", "source_record")):
            raise ValueError(f"{task}: invalid identifier")
        if row["id"] in ids:
            raise ValueError(f"{task}: duplicate observation")
        ids.add(row["id"])
        repository(row["repository"])
        sha(row["sha"])
        if not isinstance(row["provenance"], dict) or not all(
            isinstance(row["provenance"].get(key), str) and row["provenance"][key]
            for key in ("input", "locator")
        ):
            raise ValueError(f"{task}: missing provenance")
        prediction, available = utc(row["prediction_at"]), utc(row["available_at"])
        if available < prediction or (
            row["feature_observed_at"] and utc(row["feature_observed_at"]) >= prediction
        ):
            raise ValueError(f"{task}: temporal leakage or invalid target availability")
        for key, mode in FEATURES[task].items():
            value = row["features"][key]
            if value is None and mode != "count":
                continue
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or value < 0
                or (mode == "count" and type(value) is not int)
                or (mode == "rate" and value > 1)
            ):
                raise ValueError(f"{task}: invalid feature {key}")
        if task != "test":
            if type(row["target"]) is not int or row["target"] not in (0, 1):
                raise ValueError(f"{task}: invalid binary label")
            if task == "defect":
                sha(row["paired_sha"])
                pairs[row["pair_id"]].append(row)
        else:
            duration = row["duration_ms"]
            if row["target"] not in ("passed", "failure", "error", "skipped") or not row["test_id"]:
                raise ValueError("test: invalid test outcome")
            if duration is not None and (type(duration) is not int or duration < 0):
                raise ValueError("test: invalid duration")
    for pair in pairs.values():
        if len(pair) != 2 or {row["target"] for row in pair} != {0, 1}:
            raise ValueError("defect: broken pair")
        left, right = pair
        if (
            left["paired_sha"] != right["sha"]
            or right["paired_sha"] != left["sha"]
            or left["repository"] != right["repository"]
            or left["sha"] == right["sha"]
        ):
            raise ValueError("defect: inconsistent evidence")
