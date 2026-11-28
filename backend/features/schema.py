import re
from datetime import UTC, datetime
from math import isfinite

VERSION = "codepulse-features/1.0"
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")

COMMIT = {
    "changed_files": "count",
    "added_lines": "count",
    "removed_lines": "count",
    "python_complexity_delta": "signed_count",
    "dependency_additions": "count",
    "dependency_removals": "count",
    "critical_files_changed": "count",
    "repo_age_days": "number",
    "hours_since_previous_commit": "number",
    "prior_builds_30d": "count",
    "prior_build_failure_rate_30d": "rate",
    "prior_verified_labels_90d": "count",
    "prior_verified_defects_90d": "count",
    "prior_verified_defect_rate_90d": "rate",
    "prior_test_executions_30d": "count",
    "prior_test_failure_rate_30d": "rate",
    "prior_line_coverage": "rate",
}
FILE = {
    "file_kind": "category",
    "file_added_lines": "count",
    "file_removed_lines": "count",
    "file_complexity_delta": "signed_count",
    "file_dependencies_added": "count",
    "file_dependencies_removed": "count",
    "file_prior_modifications": "count",
    "file_history_capped": "flag",
    "file_is_critical": "flag",
}
SCHEMA = {"commit": COMMIT, "file": FILE}
CATEGORY_LIMIT = 32


def instant(value):
    if not isinstance(value, str):
        raise ValueError("A timezone-aware ISO timestamp is required")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("A timezone-aware ISO timestamp is required")
    return result.astimezone(UTC)


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def valid_sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def validate_value(kind, value):
    if value is None:
        return
    if kind == "category":
        if not isinstance(value, str) or not value or len(value) > 100:
            raise ValueError("Invalid category")
        return
    if kind in ("count", "signed_count", "flag"):
        if type(value) is not int or abs(value) > 2**53:
            raise ValueError("Invalid integer feature")
        if (kind == "count" and value < 0) or (kind == "flag" and value not in (0, 1)):
            raise ValueError("Invalid count or flag")
        return
    if type(value) not in (float, int) or not isfinite(value) or not 0 <= value <= 2**53:
        raise ValueError("Invalid numeric feature")
    if kind == "rate" and value > 1:
        raise ValueError("A rate must be between zero and one")


def validate_row(row):
    if row.get("schema_version") != VERSION or row.get("level") not in SCHEMA:
        raise ValueError("Unknown feature schema or level")
    keys = {
        "schema_version",
        "level",
        "id",
        "repository",
        "sha",
        "prediction_at",
        "features",
        "feature_available_at",
    }
    if row["level"] == "file":
        keys.add("path")
        if not isinstance(row.get("path"), str) or not row["path"]:
            raise ValueError("Invalid file identity")
    if set(row) != keys:
        raise ValueError("Unexpected feature row fields")
    if not valid_sha(row.get("sha")) or not isinstance(row.get("id"), str) or not row["id"]:
        raise ValueError("Invalid feature row identity")
    if not isinstance(row.get("repository"), str) or not row["repository"]:
        raise ValueError("Invalid repository identity")
    spec = SCHEMA[row["level"]]
    values, provenance = row["features"], row["feature_available_at"]
    if set(values) != set(spec) or set(provenance) != set(spec):
        raise ValueError("Feature keys do not match the schema")
    cutoff = instant(row["prediction_at"])
    for name, kind in spec.items():
        validate_value(kind, values[name])
        evidence = provenance[name]
        if values[name] is None:
            if evidence is not None:
                raise ValueError(f"Missing feature {name} must not claim evidence")
        elif evidence is None or instant(evidence) >= cutoff:
            raise ValueError(f"Temporal leakage or missing evidence for {name}")
    if row["level"] == "commit":
        for count, rate in (
            ("prior_builds_30d", "prior_build_failure_rate_30d"),
            ("prior_verified_labels_90d", "prior_verified_defect_rate_90d"),
            ("prior_test_executions_30d", "prior_test_failure_rate_30d"),
        ):
            if bool(values[count]) != (values[rate] is not None):
                raise ValueError("Historical count and rate disagree")
        if values["prior_verified_labels_90d"] is not None:
            if values["prior_verified_defects_90d"] is None or not (
                0 <= values["prior_verified_defects_90d"] <= values["prior_verified_labels_90d"]
            ):
                raise ValueError("Verified defect counts disagree")
            if values["prior_verified_labels_90d"] and values["prior_verified_defect_rate_90d"] != (
                values["prior_verified_defects_90d"] / values["prior_verified_labels_90d"]
            ):
                raise ValueError("Verified defect rate disagrees with the counts")
        if values["changed_files"] is not None and values["critical_files_changed"] is not None:
            if values["critical_files_changed"] > values["changed_files"]:
                raise ValueError("Critical file count exceeds changed file count")
    return row
