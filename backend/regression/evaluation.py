"""Run historical replay and isolated controlled pytest experiments."""

import argparse
import json
import random
import subprocess
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from defusedxml.ElementTree import fromstring

from backend.analysis.dependencies import analyze
from backend.regression.engine import Candidate, Observation, features, optimize
from backend.security.sandbox import committed_snapshot, pytest_in_container


def read_reference(path):
    groups = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        groups[(row["repository"], row["source_record"])].append(row)
    return sorted(groups.values(), key=lambda rows: rows[0]["prediction_at"])


def metrics(order, outcomes, critical, observed_coverage):
    duration = 0
    first_failure = None
    failures = {key for key, (status, _) in outcomes.items() if status in {"failed", "error"}}
    selected_failures = failures.intersection(order)
    covered = set()
    for key in order:
        if key not in outcomes:
            continue
        duration += outcomes[key][1]
        covered.update(observed_coverage.get(key, ()))
        if key in failures and first_failure is None:
            first_failure = duration
    total = sum(value[1] for value in outcomes.values())
    return {
        "failing_tests_detected_percent": 100 * len(selected_failures) / len(failures)
        if failures
        else None,
        "total_test_execution_ms": duration,
        "time_to_first_failure_ms": first_failure,
        "test_cost_reduction_percent": 100 * (total - duration) / total if total else None,
        "missed_failures": len(failures - selected_failures),
        "critical_module_coverage_percent": 100 * len(covered & critical) / len(critical)
        if critical and observed_coverage
        else None,
        "selected_without_observed_outcome": sorted(set(order) - outcomes.keys()),
        "order": order,
    }


def compare(candidates, now, impact, outcomes, coverage, budget, critical, fallback):
    evidence = {test.key: features(test, now, impact, fallback) for test in candidates}
    known = sorted(evidence)
    mandatory = [test.key for test in candidates if test.mandatory]

    def fit(order):
        remaining = budget
        picked = []
        if sum(evidence[key]["estimated_duration_ms"] for key in mandatory) > budget:
            return picked
        for key in [*mandatory, *(key for key in order if key not in mandatory)]:
            cost = evidence[key]["estimated_duration_ms"]
            if cost <= remaining:
                picked.append(key)
                remaining -= cost
        return picked

    def ranked(feature):
        return fit(sorted(known, key=lambda key: (-(evidence[key][feature] or 0), key)))

    result = optimize(candidates, now, impact, budget, fallback, critical)
    orders = {
        "all": sorted(outcomes),
        "shortest": fit(
            sorted(known, key=lambda key: (evidence[key]["estimated_duration_ms"], key))
        ),
        "failure_frequency": ranked("failure_frequency"),
        "dependency_only": ranked("dependency_impact"),
        "budget_optimizer": [test["test_id"] for test in result["selected"]],
    }
    for seed in range(20):
        order = known.copy()
        random.Random(seed).shuffle(order)
        orders[f"random_{seed:02}"] = fit(order)
    return {key: metrics(order, outcomes, critical, coverage) for key, order in orders.items()}


def historical(path, budget, fallback):
    history = defaultdict(list)
    report = []
    for rows in read_reference(path):
        first = rows[0]
        now = datetime.fromisoformat(first["prediction_at"])
        repo = first["repository"]
        candidates = []
        for (repository, key), observations in sorted(history.items()):
            if repo == repository:
                prior = tuple(
                    row
                    for row in observations
                    if row.available_at < now and row.sha != first["sha"]
                )
                if any(row.available_at < now for row in observations):
                    candidates.append(Candidate(key, key, prior))
        outcomes = {row["test_id"]: (row["target"], row["duration_ms"]) for row in rows}
        report.append(
            {
                "run": first["source_record"],
                "known_candidates": len(candidates),
                "outcomes": outcomes,
                "results": compare(candidates, now, {}, outcomes, {}, budget, set(), fallback),
            }
        )
        for row in rows:
            history[repo, row["test_id"]].append(
                Observation(
                    row["sha"],
                    datetime.fromisoformat(row["available_at"]),
                    row["target"],
                    row["duration_ms"],
                )
            )
    return report


# The controlled repository exercises real assertions and uses delays to vary test costs.
TESTS = {
    "a_smoke": ("core", 0.010),
    "b_slow": ("core", 0.120),
    "c_billing": ("billing", 0.035),
    "d_ui": ("ui", 0.045),
    "e_fast_unrelated": ("logging_helper", 0.008),
    "f_inventory": ("inventory", 0.055),
}
PROFILE = """import json
import sys
from pathlib import Path

import pytest

coverage = {}

@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    observed = set()
    def trace(frame, event, arg):
        if event == "call":
            module = frame.f_globals.get("__name__", "")
            if module.startswith("app."):
                observed.add(module)
    sys.setprofile(trace)
    try:
        return (yield)
    finally:
        sys.setprofile(None)
        coverage[item.name] = sorted(observed)

def pytest_sessionfinish(session):
    Path("observed.json").write_text(json.dumps(coverage), encoding="utf-8")
"""


def controlled(budget):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    def write(path, content):
        destination = repo / path
        destination.parent.mkdir(exist_ok=True, parents=True)
        destination.write_text(content, encoding="utf-8")

    def commit():
        git("add", "app", "tests", "conftest.py")
        git(
            "-c",
            "user.name=CodePulse Experiment",
            "-c",
            "user.email=experiment@example.invalid",
            "commit",
            "-qm",
            "Controlled experiment",
        )
        return git("rev-parse", "HEAD")

    def run():
        _, _, archive = committed_snapshot(repo)
        result = pytest_in_container(archive, "profile", ["tests"])
        outcomes = {}
        for case in fromstring(result.output, forbid_dtd=True).iter("testcase"):
            status = "failed" if case.find("failure") is not None else "passed"
            outcomes[case.attrib["name"]] = status, round(float(case.attrib["time"]) * 1000)
        assert len(outcomes) == len(TESTS)
        return outcomes, json.loads(result.coverage)

    with tempfile.TemporaryDirectory(prefix="codepulse-regression-") as directory:
        repo = Path(directory)
        git("init", "-q")
        write("conftest.py", PROFILE)
        for name, (module, delay) in TESTS.items():
            write(f"app/{module}.py", "def check(): return 1\n")
            write(
                f"tests/test_{name}.py",
                f"import time\nfrom app.{module} import check\n\n"
                f"def test_{name}():\n    time.sleep({delay})\n    assert check() == 1\n",
            )
        base = commit()
        previous, prior_coverage = run()
        observed_at = datetime.now(UTC)
        assert all(status == "passed" for status, _ in previous.values())
        report = []
        for changed in [("core",), ("billing", "ui"), ("inventory",)]:
            git("checkout", "--detach", base)
            for module in changed:
                write(f"app/{module}.py", "def check(): return 0\n")
            head = commit()
            now = datetime.now(UTC)
            snapshot = analyze(repo, base, head)["head"]
            impact = {row["module"]: row for row in snapshot["affected"]}
            critical = {"app.core", "app.billing"}
            candidates = [
                Candidate(
                    key,
                    key,
                    (Observation(base, observed_at, *previous[key]),),
                    tuple(
                        module
                        for module, tests in snapshot["tests_by_module"].items()
                        if f"tests.{key}" in tests
                    ),
                    tuple(prior_coverage[key]),
                    mandatory=(key == "test_a_smoke"),
                )
                for key in sorted(previous)
            ]
            outcomes, coverage = run()
            assert sum(status == "failed" for status, _ in outcomes.values()) == sum(
                module in changed for module, _ in TESTS.values()
            )
            report.append(
                {
                    "changed": changed,
                    "critical_modules": sorted(critical),
                    "prior_outcomes": previous,
                    "prior_coverage": prior_coverage,
                    "outcomes": outcomes,
                    "observed_coverage": coverage,
                    "results": compare(
                        candidates, now, impact, outcomes, coverage, budget, critical, 100
                    ),
                }
            )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reference", type=Path, default=Path("data-processing/reference/test.jsonl")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget-ms", type=int, default=75)
    parser.add_argument("--replay-budget-ms", type=int, default=3000)
    parser.add_argument("--replay-unknown-duration-ms", type=int, default=1000)
    args = parser.parse_args()
    if min(args.budget_ms, args.replay_budget_ms, args.replay_unknown_duration_ms) <= 0:
        parser.error("budget must be positive")
    replay = historical(args.reference, args.replay_budget_ms, args.replay_unknown_duration_ms)
    report = {
        "budget_ms": args.budget_ms,
        "historical_replay": replay,
        "replay_budget_ms": args.replay_budget_ms,
        "replay_unknown_duration_ms": args.replay_unknown_duration_ms,
        "model_training": {
            "status": "insufficient_verified_failure_labels",
            "historical_observations": sum(len(row["outcomes"]) for row in replay),
            "historical_failures": sum(
                status in {"failed", "error"}
                for row in replay
                for status, _ in row["outcomes"].values()
            ),
        },
        "controlled": controlled(args.budget_ms),
    }
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
