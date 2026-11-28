from copy import deepcopy

import pytest

from backend.features import build_features, fit_preprocessor, transform
from backend.features.schema import validate_row

REPO = "acme/service"
CURRENT = "a" * 40
PRIOR = "b" * 40
OLDER = "c" * 40
CUTOFF = "2026-04-10T12:00:00Z"
EARLIER = "2026-04-09T12:00:00Z"


def event(kind, identifier, value, *, sha=PRIOR, time=EARLIER, available=EARLIER):
    return {
        "repository": REPO,
        "sha": sha,
        "id": identifier,
        "kind": kind,
        "value": value,
        "occurred_at": time,
        "available_at": available,
    }


def record(identity="example"):
    return {
        "id": identity,
        "repository": REPO,
        "sha": CURRENT,
        "prediction_at": CUTOFF,
        "repository_metadata": {"created_at": "2026-04-01T12:00:00Z", "available_at": EARLIER},
        "critical_policy": {"prefixes": ["core"], "available_at": EARLIER},
        "analysis": {
            "available_at": EARLIER,
            "result": {
                "head_sha": CURRENT,
                "base_sha": PRIOR,
                "status": "complete",
                "version": "python-ast-radon-1",
                "summary": {"changed_files": 1, "added_lines": 6, "deleted_lines": 2},
                "files": [
                    {
                        "path": "core/main.py",
                        "previous_path": "old/main.py",
                        "test_file": False,
                        "added_lines": 6,
                        "deleted_lines": 2,
                        "previous": {"status": "analyzed", "cyclomatic_complexity": 3},
                        "current": {"status": "analyzed", "cyclomatic_complexity": 5},
                        "dependency_changes": {"added": ["json"], "removed": []},
                        "history": {"prior_commits": 4, "capped": False},
                    }
                ],
            },
        },
        "history": [
            event("commit", "previous", None),
            event("build", "build-1", 1),
            event("build", "build-2", 0, sha=OLDER),
            event("verified_defect", "verified", 1),
            event("verified_defect", "verified-clean", 0, sha=OLDER),
            event("test", "test-1", 1),
            event("test", "test-2", 0),
            event("coverage", "coverage", 0.72),
        ],
    }


def test_extract_exact_commit_file_repository_and_history_features():
    output = build_features(record())
    assert output["commit"]["features"] == {
        "changed_files": 1,
        "added_lines": 6,
        "removed_lines": 2,
        "python_complexity_delta": 2,
        "dependency_additions": 1,
        "dependency_removals": 0,
        "critical_files_changed": 1,
        "repo_age_days": 9,
        "hours_since_previous_commit": 24,
        "prior_builds_30d": 2,
        "prior_build_failure_rate_30d": 0.5,
        "prior_verified_labels_90d": 2,
        "prior_verified_defects_90d": 1,
        "prior_verified_defect_rate_90d": 0.5,
        "prior_test_executions_30d": 2,
        "prior_test_failure_rate_30d": 0.5,
        "prior_line_coverage": 0.72,
    }
    assert output["files"][0]["features"] == {
        "file_kind": "python",
        "file_added_lines": 6,
        "file_removed_lines": 2,
        "file_complexity_delta": 2,
        "file_dependencies_added": 1,
        "file_dependencies_removed": 0,
        "file_prior_modifications": 4,
        "file_history_capped": 0,
        "file_is_critical": 1,
    }


def test_future_current_and_other_repository_evidence_cannot_affect_features():
    base = record()
    augmented = deepcopy(base)
    augmented["history"] += [
        event("build", "build-1", 0, available=CUTOFF),
        event("test", "future", 1, available="2026-04-11T12:00:00Z"),
        event("verified_defect", "current", 1, sha=CURRENT),
        {**event("build", "other", 1), "repository": "someone/else"},
        event(
            "coverage",
            "outside",
            0.12,
            time="2026-04-11T00:00:00Z",
            available="2026-04-12T00:00:00Z",
        ),
        event("build", "build-1", 1),
    ]
    assert build_features(augmented) == build_features(base)
    augmented["repository_metadata"]["available_at"] = CUTOFF
    augmented["critical_policy"]["available_at"] = CUTOFF
    result = build_features(augmented)
    assert result["commit"]["features"]["repo_age_days"] is None
    assert result["commit"]["features"]["critical_files_changed"] is None
    augmented["analysis"]["available_at"] = CUTOFF
    result = build_features(augmented)
    assert result["files"] == [] and result["commit"]["features"]["changed_files"] is None


def test_partial_analysis_and_history_validation():
    payload = record()
    payload["analysis"]["result"]["summary"]["changed_files"] = 7
    payload["analysis"]["result"]["status"] = "partial"
    values = build_features(payload)["commit"]["features"]
    assert values["changed_files"] == 7
    assert values["critical_files_changed"] is None and values["python_complexity_delta"] is None
    payload["history"].append(event("build", "build-1", 0))
    with pytest.raises(ValueError, match="Conflicting historical evidence"):
        build_features(payload)
    payload["history"] = [event("build", "future occurrence", 1, time=CUTOFF)]
    with pytest.raises(ValueError, match="before it occurred"):
        build_features(payload)


def test_schema_rejects_future_timestamps_targets_and_inconsistent_values():
    row = build_features(record())["commit"]
    future = deepcopy(row)
    future["feature_available_at"]["added_lines"] = CUTOFF
    with pytest.raises(ValueError, match="Temporal leakage"):
        validate_row(future)
    wrong = deepcopy(row)
    wrong["features"]["prior_verified_defects_90d"] = 3
    with pytest.raises(ValueError, match="defect counts"):
        validate_row(wrong)
    row["features"]["current_build_duration"] = 99
    with pytest.raises(ValueError, match="Feature keys"):
        validate_row(row)


def test_fit_uses_only_train_and_inference_freezes_encoding_and_scaling():
    early = build_features(record("one"))["files"][0]
    late = build_features(record("two"))["files"][0]
    late["features"]["file_added_lines"] = 10
    heldout = build_features(record("test"))["files"][0]
    heldout["features"]["file_kind"] = "novel"
    heldout["features"]["file_added_lines"] = 800000
    assignments = {early["id"]: "train", late["id"]: "train", heldout["id"]: "test"}
    artifact = fit_preprocessor([early, late, heldout], assignments, level="file")
    assert artifact == fit_preprocessor([late, early], assignments, level="file")
    assert artifact["numeric"]["file_added_lines"] == {"fill": 8, "center": 8, "scale": 2}
    assert artifact["categories"]["file_kind"] == ["python"]
    names = artifact["feature_names"]
    vector = transform(heldout, artifact)["values"]
    assert vector[names.index("file_kind=unseen")] == 1
    assert vector[names.index("file_added_lines")] == (800000 - 8) / 2
    heldout["features"]["file_added_lines"] = None
    heldout["feature_available_at"]["file_added_lines"] = None
    vector = transform(heldout, artifact)["values"]
    assert vector[names.index("file_added_lines")] == 0
    assert vector[names.index("file_added_lines__missing")] == 1


def test_all_missing_train_columns_are_finite_and_artifact_mismatches_fail():
    payload = record()
    payload.pop("analysis")
    payload["history"] = []
    row = build_features(payload)["commit"]
    artifact = fit_preprocessor([row], {row["id"]: "train"}, scale=False)
    assert artifact["numeric"]["prior_line_coverage"] == {"fill": 0, "center": 0, "scale": 1}
    assert all(value in (0, 1, 9) for value in transform(row, artifact)["values"])
    artifact["schema_version"] = "unrecognized"
    with pytest.raises(ValueError, match="Unsupported preprocessing"):
        transform(row, artifact)
    with pytest.raises(ValueError, match="missing rows"):
        fit_preprocessor([row], {row["id"]: "train", "not-provided": "train"})
