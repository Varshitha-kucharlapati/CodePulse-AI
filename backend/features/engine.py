import json
from datetime import timedelta
from pathlib import PurePosixPath

from backend.features.schema import (
    SCHEMA,
    VERSION,
    instant,
    iso,
    valid_sha,
    validate_row,
    validate_value,
)

KINDS = {"build", "verified_defect", "test", "coverage", "commit"}
ANALYSIS_VERSION = "python-ast-radon-1"


class FeatureRow:
    def __init__(self, record, level, identity):
        self.cutoff = instant(record["prediction_at"])
        self.data = {
            "schema_version": VERSION,
            "level": level,
            "id": identity,
            "repository": record["repository"],
            "sha": record["sha"],
            "prediction_at": iso(self.cutoff),
            "features": dict.fromkeys(SCHEMA[level]),
            "feature_available_at": dict.fromkeys(SCHEMA[level]),
        }

    def put(self, name, value, available):
        if value is not None:
            self.data["features"][name] = value
            self.data["feature_available_at"][name] = iso(available)

    def finish(self):
        return validate_row(self.data)


def visible(receipt, cutoff):
    if receipt is None:
        return None
    received = instant(receipt["available_at"])
    return received if received < cutoff else None


def events(record, cutoff):
    """Filter by identity and availability before deduplicating visible observations."""
    selected = {}
    for item in record.get("history", []):
        if item.get("repository") != record["repository"] or item.get("sha") == record["sha"]:
            continue
        available = visible(item, cutoff)
        if available is None:
            continue
        occurred = instant(item["occurred_at"])
        if occurred > available:
            raise ValueError("Historical event is available before it occurred")
        kind, identifier = item["kind"], item["id"]
        if (
            kind not in KINDS
            or not isinstance(identifier, str)
            or not identifier
            or not valid_sha(item.get("sha"))
        ):
            raise ValueError("Invalid historical event identity")
        value = item.get("value")
        if kind == "coverage":
            validate_value("rate", value)
            if value is None:
                continue
        elif kind in {"build", "verified_defect", "test"}:
            validate_value("flag", value)
            if value is None:
                continue
        elif value is not None:
            raise ValueError("Commit observations have no outcome")
        # A benchmark may record the same verified label more than once.
        key = (kind, item["sha"] if kind in {"commit", "verified_defect"} else identifier)
        canonical = (item["sha"], occurred, value)
        previous = selected.get(key)
        if previous is not None and previous[0] != canonical:
            raise ValueError("Conflicting historical evidence")
        if previous is None or available < previous[1]:
            selected[key] = (canonical, available)
    return [(kind, event, observed) for (kind, _), (event, observed) in selected.items()]


def historical(row, history):
    cutoff = row.cutoff
    logic = (
        ("build", 30, "prior_builds_30d", "prior_build_failure_rate_30d"),
        ("verified_defect", 90, "prior_verified_labels_90d", "prior_verified_defect_rate_90d"),
        ("test", 30, "prior_test_executions_30d", "prior_test_failure_rate_30d"),
    )
    for kind, days, count_name, rate_name in logic:
        window = [
            (event[2], observed)
            for key, event, observed in history
            if key == kind and cutoff - timedelta(days=days) <= event[1] < cutoff
        ]
        if window:
            last = max(item[1] for item in window)
            total = sum(item[0] for item in window)
            row.put(count_name, len(window), last)
            row.put(rate_name, total / len(window), last)
            if kind == "verified_defect":
                row.put("prior_verified_defects_90d", total, last)
    commits = [(event[1], observed) for kind, event, observed in history if kind == "commit"]
    if commits:
        occurred, observed = max(commits)
        row.put("hours_since_previous_commit", (cutoff - occurred).total_seconds() / 3600, observed)
    coverage = [
        (event[1], observed, event[2]) for kind, event, observed in history if kind == "coverage"
    ]
    if coverage:
        _, last, value = max(coverage)
        row.put("prior_line_coverage", value, last)


def is_critical(path, prefixes):
    return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


def critical_prefixes(policy):
    values = policy["prefixes"]
    if not isinstance(values, list) or any(
        not isinstance(value, str)
        or not value
        or value.startswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        for value in values
    ):
        raise ValueError("Invalid critical path prefix")
    return values


def file_values(record, file, analysis_at, policy, policy_at):
    path = file["path"]
    row = FeatureRow(record, "file", json.dumps([record["id"], path], separators=(",", ":")))
    row.data["path"] = path
    previous, current = file["previous"], file["current"]
    statuses = {previous["status"], current["status"]}
    kind = (
        "binary"
        if "binary" in statuses
        else "python_test"
        if file["test_file"]
        else "python"
        if any(PurePosixPath(p).suffix.lower() == ".py" for p in (path, file["previous_path"]))
        else "other"
    )
    row.put("file_kind", kind, analysis_at)
    row.put("file_added_lines", file["added_lines"], analysis_at)
    row.put("file_removed_lines", file["deleted_lines"], analysis_at)
    if statuses <= {"absent", "analyzed"}:
        before = 0 if previous["status"] == "absent" else previous["cyclomatic_complexity"]
        after = 0 if current["status"] == "absent" else current["cyclomatic_complexity"]
        if before is None or after is None:
            raise ValueError("Analyzed Python file lacks its complexity metric")
        validate_value("count", before)
        validate_value("count", after)
        row.put("file_complexity_delta", after - before, analysis_at)
    if file.get("dependency_changes") is not None:
        row.put(
            "file_dependencies_added", len(set(file["dependency_changes"]["added"])), analysis_at
        )
        row.put(
            "file_dependencies_removed",
            len(set(file["dependency_changes"]["removed"])),
            analysis_at,
        )
    if file.get("history") is not None:
        if type(file["history"]["capped"]) is not bool:
            raise ValueError("Invalid file history cap flag")
        row.put("file_prior_modifications", file["history"]["prior_commits"], analysis_at)
        row.put("file_history_capped", int(file["history"]["capped"]), analysis_at)
    if policy_at is not None:
        value = int(is_critical(path, policy) or is_critical(file["previous_path"], policy))
        row.put("file_is_critical", value, max(analysis_at, policy_at))
    return row.finish()


def analysis_features(record, row):
    evidence = record.get("analysis")
    analysis_at = visible(evidence, row.cutoff)
    if analysis_at is None:
        return []
    data = evidence["result"]
    if data.get("version") != ANALYSIS_VERSION or data.get("head_sha") != record["sha"]:
        raise ValueError("Source analysis version or commit does not match")
    if not valid_sha(data.get("base_sha")) or data.get("status") not in {"complete", "partial"}:
        raise ValueError("Invalid analysis revisions or status")
    summary = data.get("summary")
    if summary is None:
        return []
    for feature, source in (
        ("changed_files", "changed_files"),
        ("added_lines", "added_lines"),
        ("removed_lines", "deleted_lines"),
    ):
        row.put(feature, summary[source], analysis_at)
    policy = record.get("critical_policy")
    policy_at = visible(policy, row.cutoff)
    prefixes = critical_prefixes(policy) if policy_at else []
    files = [file_values(record, file, analysis_at, prefixes, policy_at) for file in data["files"]]
    if len({file["path"] for file in files}) != len(files) or len(files) > summary["changed_files"]:
        raise ValueError("Inconsistent analysis file inventory")
    if len(files) == summary["changed_files"]:
        for feature, file_feature in (
            ("python_complexity_delta", "file_complexity_delta"),
            ("dependency_additions", "file_dependencies_added"),
            ("dependency_removals", "file_dependencies_removed"),
        ):
            python = [
                file["features"]
                for file, source in zip(files, data["files"], strict=True)
                if any(
                    PurePosixPath(source[path_key]).suffix.lower() == ".py"
                    for path_key in ("path", "previous_path")
                )
            ]
            if all(file[file_feature] is not None for file in python):
                row.put(feature, sum(file[file_feature] for file in python), analysis_at)
        if policy_at:
            row.put(
                "critical_files_changed",
                sum(file["features"]["file_is_critical"] for file in files),
                max(analysis_at, policy_at),
            )
    return files


def build_features(record):
    """Use the same point-in-time builder in training and inference."""
    row = FeatureRow(record, "commit", record["id"])
    historical(row, events(record, row.cutoff))
    repository = record.get("repository_metadata")
    known_at = visible(repository, row.cutoff)
    if known_at is not None and repository.get("created_at") is not None:
        created = instant(repository["created_at"])
        if created > known_at:
            raise ValueError("Repository creation follows its availability")
        row.put("repo_age_days", (row.cutoff - created).total_seconds() / 86400, known_at)
    files = analysis_features(record, row)
    return {"commit": row.finish(), "files": files}
