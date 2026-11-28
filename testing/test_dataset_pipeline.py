from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from codepulse_dataset.io import hash_file, iso, read_json, utc
from codepulse_dataset.prepare import (
    ci_features,
    dedup_builds,
    load_experiments,
    recommendation_rows,
)
from codepulse_dataset.sources import actions_row, build_record
from codepulse_dataset.splits import assign
from codepulse_dataset.validation import validate

A = "a" * 40
B = "b" * 40
C = "c" * 40


def time(day, second=0):
    return datetime(2026, 1, day, second=second, tzinfo=UTC)


def build(identity, commit, start, end, target=0, repo="owner/repo"):
    return build_record(
        "github_actions", repo, identity, commit, start, end, target, identity, "fixture"
    )


def test_current_and_unfinished_outcomes_never_enter_ci_features():
    values = [
        build("future-outcome", A, time(1), time(5), 1),
        build("same-sha", B, time(2), time(2, 1), 1),
        build("strict-tie", C, time(3), time(4), 1),
        build("target", B, time(4), time(6), 1),
        build("later", C, time(6, 1), time(7), 0),
    ]
    rows = ci_features(dedup_builds(values, Counter()))
    validate("ci", rows)
    by_id = {item["source_record"]: item for item in rows}
    target = by_id["target"]
    assert target["features"] == {"prior_completed_30d": 0, "prior_failure_rate_30d": None}
    assert by_id["later"]["features"]["prior_completed_30d"] == 3
    target["features"]["current_build_duration"] = 53
    with pytest.raises(ValueError, match="unapproved feature"):
        validate("ci", rows)


def test_conflicting_builds_are_removed_and_non_binary_outcomes_excluded():
    duplicate = build("1", A, time(1), time(2))
    conflict = build("1", A, time(1), time(2), 1)
    dropped = Counter()
    assert not dedup_builds([duplicate, duplicate.copy(), conflict], dropped)
    assert dropped == {"ci:duplicate_build_or_job": 1, "ci:conflicting_build_evidence": 1}
    data = {
        "id": "9007199254740999",
        "run_attempt": "2.0",
        "status": "completed",
        "conclusion": "failure",
        "head_sha": A,
        "created_at": iso(time(1)),
        "run_started_at": iso(time(2)),
        "updated_at": iso(time(3)),
    }
    row = actions_row(data, "owner/repo", "fixture", "record", dropped)
    assert row["source_record"] == "9007199254740999:2"
    assert row["target"] == 1
    data["conclusion"] = "cancelled"
    assert actions_row(data, "owner/repo", "fixture", "record", dropped) is None
    assert dropped["actions:excluded_status:cancelled"] == 1


def test_splits_purge_shared_sha_late_labels_and_cross_repository_leakage():
    values = [
        build("a", A, time(1), time(2), repo="owner/train"),
        build("b", A, time(5), time(6), repo="owner/test"),
        build("late-label", B, time(2), time(4), repo="owner/train"),
        build("val", C, time(3, 1), time(4), repo="owner/val"),
        build("train", "d" * 40, time(1), time(2), repo="owner/train"),
        build("test", "e" * 40, time(5), time(6), repo="owner/test"),
    ]
    spec = {
        "train_end": iso(time(3)),
        "validation_end": iso(time(5)),
        "validation_repositories": ["owner/val"],
        "test_repositories": ["owner/test"],
    }
    rows = dedup_builds(values, Counter())
    membership = {item["id"].rsplit("/", 1)[-1]: item for item in assign(rows, spec, True)}
    assert membership["a"]["reason"] == membership["b"]["reason"] == "group_crosses_time_boundary"
    assert membership["late-label"]["reason"] == "label_not_mature_at_cutoff"
    assert [membership[fold]["fold"] for fold in ("train", "val", "test")] == [
        "train",
        "validation",
        "test",
    ]


def test_prior_test_duration_is_used_only_from_completed_observations(tmp_path):
    (tmp_path / "synthetic.json").write_text('{"classification":"synthetic"}', encoding="utf-8")
    dropped = Counter()
    assert load_experiments(tmp_path, dropped, {}) == ([], [])
    assert dropped["controlled:synthetic_or_unclassified"] == 1
    runs = [
        (
            "controlled_pytest",
            "owner/repo",
            "one",
            A,
            time(1),
            time(2),
            {"test"},
            [("test", "failure", 30)],
            "evidence",
        ),
        (
            "controlled_pytest",
            "owner/repo",
            "two",
            A,
            time(2),
            time(3),
            {"test"},
            [("test", "passed", 80)],
            "evidence",
        ),
        (
            "controlled_pytest",
            "owner/repo",
            "three",
            A,
            time(4),
            time(5),
            {"test"},
            [("test", "passed", 90), ("future", "passed", 1)],
            "evidence",
        ),
    ]
    rows = recommendation_rows(runs, dropped)
    validate("test", rows)
    assert len(rows) == 3
    assert rows[1]["features"]["prior_mean_duration_ms"] is None
    last = rows[-1]
    assert last["duration_ms"] == 90
    assert last["features"]["prior_mean_duration_ms"] == 55
    assert utc(last["feature_observed_at"]) < utc(last["prediction_at"])
    assert dropped["tests:no_pre_prediction_candidate_evidence"] == 1


def test_reference_manifest_outputs_match():
    output = Path(__file__).resolve().parents[1] / "data-processing" / "reference"
    manifest = read_json(output / "manifest.json")
    assert manifest["dataset_schema_version"] == 1
    for name, digest in manifest["outputs"].items():
        assert hash_file(output / name) == digest
