from datetime import UTC, datetime, timedelta

from backend.regression.engine import Candidate, Observation, optimize

NOW = datetime(2026, 1, 1, tzinfo=UTC)
IMPACT = {"core": {"impact_score": 0.9, "criticality": 0.8}}


def test_mandatory_infeasibility_is_explicit():
    mandatory = Candidate("critical", "critical", mandatory=True)
    plan = optimize([mandatory], NOW, IMPACT, 99, 100, {"core"})
    assert plan["status"] == "mandatory_budget_infeasible"
    assert plan["mandatory_required_ms"] == 100
    assert plan["selected"] == []
    assert plan["unselected"][0]["mandatory"]
    assert plan["estimated_wider_budget_ms"] == 100


def test_marginal_coverage_reduces_redundancy_and_exposes_flakiness():
    prior = NOW - timedelta(days=1)
    passed = Observation("previous", prior, "passed", 10)
    failed = Observation("previous", prior, "failed", 10)
    candidates = [
        Candidate("a", "a", (passed,), ("core",), ("core",), mandatory=True),
        Candidate("b", "b", (failed, passed), ("core",), ("core",)),
        Candidate("c", "c", (passed,), ("core",), ("other",)),
    ]
    impact = {**IMPACT, "other": {"impact_score": 0.2, "criticality": 0.1}}
    plan = optimize(candidates, NOW, impact, 30, 100, {"core", "other"})
    assert [row["test_id"] for row in plan["selected"]] == ["a", "c", "b"]
    assert plan["estimated_selected_ms"] == 30
    assert plan["confirmed_critical_coverage"] == ["core", "other"]
    assert plan["selected"][-1]["features"]["observed_flaky"]
    assert plan["selected"][-1]["features"]["failure_frequency"] == 0.5


def test_supplied_probabilities_change_priority():
    candidates = [
        Candidate("a", "a", failure_probability=0.1),
        Candidate("b", "b", failure_probability=0.8),
    ]
    plan = optimize(candidates, NOW, {}, 100, 100)
    assert plan["method"] == "test_failure_probability"
    assert plan["selected"][0]["test_id"] == "b"


def test_future_and_cutoff_observations_cannot_change_recommendations():
    prior = Observation("older", NOW - timedelta(minutes=1), "passed", 10)
    baseline = Candidate("a", "a", (prior,), ("core", "unaffected"))
    later = (
        Observation("future", NOW + timedelta(days=1), "failed", 500),
        Observation("at-cutoff", NOW, "failed", 400),
    )
    contaminated = Candidate("a", "a", (prior, *later), baseline.dependencies)
    expected = optimize([baseline], NOW, IMPACT, 10, 100)
    assert expected["estimated_selected_ms"] == 10
    assert optimize([contaminated], NOW, IMPACT, 10, 100) == expected
