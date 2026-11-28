"""Deterministic serial test scheduling with a hard estimated-time budget."""

from dataclasses import dataclass
from datetime import datetime
from heapq import heapify, heappop, heappush


@dataclass(frozen=True)
class Observation:
    sha: str
    available_at: datetime
    outcome: str
    duration_ms: int | None


@dataclass(frozen=True)
class Candidate:
    key: str
    name: str
    history: tuple[Observation, ...] = ()
    dependencies: tuple[str, ...] = ()
    coverage: tuple[str, ...] = ()
    mandatory: bool = False
    failure_probability: float | None = None


def features(test, now, impact, unknown_ms):
    prior = sorted(
        (row for row in test.history if row.available_at < now), key=lambda row: row.available_at
    )
    failures = [row for row in prior if row.outcome in {"failed", "error"}]
    times = [row.duration_ms for row in prior if row.duration_ms is not None]
    outcomes = {}
    for row in prior:
        outcomes.setdefault(row.sha, set()).add(row.outcome in {"failed", "error"})
    mixed = sum(len(values) > 1 for values in outcomes.values())
    affected = [impact[module] for module in test.dependencies if module in impact]
    relevance = max((module["impact_score"] for module in affected), default=0)
    criticality = max((module["criticality"] for module in affected), default=0)
    return {
        "observations": len(prior),
        "failure_frequency": len(failures) / len(prior) if prior else None,
        "days_since_failure": (now - failures[-1].available_at).total_seconds() / 86400
        if failures
        else None,
        "previous_duration_ms": times[-1] if times else None,
        "estimated_duration_ms": max(1, max(times[-5:])) if times else unknown_ms,
        "dependency_impact": relevance,
        "module_criticality": criticality,
        "same_sha_mixed_outcomes": mixed,
        "observed_flaky": bool(mixed),
        "outcome_consistency": 1 - mixed / len(outcomes) if outcomes else None,
        "historical_coverage": list(test.coverage),
    }


def optimize(candidates, now, impact, budget_ms, unknown_ms, critical_modules=()):
    critical = set(critical_modules)
    rows = {}
    for test in candidates:
        evidence = features(test, now, impact, unknown_ms)
        modules = set(test.coverage) & (impact.keys() | critical)
        recency = evidence["days_since_failure"]
        signal = test.failure_probability
        if signal is None:
            signal = evidence["failure_frequency"] or 0
        value = (
            0.05
            + 3 * signal
            + 2 * evidence["dependency_impact"]
            + evidence["module_criticality"]
            + (0.25 / (1 + recency) if recency is not None else 0)
        )
        if evidence["observed_flaky"]:
            value *= 0.75
        rows[test.key] = (test, evidence, modules, value)

    remaining = budget_ms
    selected = []
    covered = set()

    def take(key, utility):
        nonlocal remaining
        test, evidence, modules, _ = rows[key]
        remaining -= evidence["estimated_duration_ms"]
        covered.update(modules)
        selected.append(
            {
                "test_id": key,
                "name": test.name,
                "mandatory": test.mandatory,
                "failure_probability": test.failure_probability,
                "features": evidence,
                "affected_modules": list(test.dependencies),
                "selection_utility": utility,
            }
        )

    mandatory = sorted(key for key, (test, *_rest) in rows.items() if test.mandatory)
    mandatory_ms = sum(rows[key][1]["estimated_duration_ms"] for key in mandatory)
    estimated_suite = sum(evidence["estimated_duration_ms"] for _, evidence, _, _ in rows.values())
    uncertainty = []
    if not candidates or all(not row[1]["observations"] for row in rows.values()):
        uncertainty.append("execution_history_missing")
    if any(row[1]["previous_duration_ms"] is None for row in rows.values()):
        uncertainty.append("duration_estimates_missing")
    if impact and not any(row[2] for row in rows.values()):
        uncertainty.append("affected_module_coverage_missing")

    if mandatory_ms <= budget_ms:
        for key in mandatory:
            take(key, None)
        pending = {
            key
            for key, (_, evidence, _, _) in rows.items()
            if key not in mandatory and evidence["estimated_duration_ms"] <= remaining
        }
        # Recompute marginal coverage only when the covered set changes.

        def priority(key):
            _, evidence, modules, value = rows[key]
            gain = modules - covered
            utility = value + len(gain) + 2 * len(gain & critical)
            return -utility / evidence["estimated_duration_ms"], key, len(covered)

        queue = [priority(key) for key in pending]
        heapify(queue)
        while queue:
            score, key, coverage_count = heappop(queue)
            if rows[key][1]["estimated_duration_ms"] > remaining:
                continue
            if coverage_count != len(covered):
                heappush(queue, priority(key))
                continue
            take(key, -score)

    if critical - covered:
        uncertainty.append("critical_coverage_unconfirmed")
    if rows and len(selected) < len(rows) and uncertainty:
        wider = max(estimated_suite, budget_ms)
    else:
        wider = None
    selected_ids = {row["test_id"] for row in selected}
    return {
        "status": (
            "mandatory_budget_infeasible"
            if mandatory_ms > budget_ms
            else "ready"
            if selected
            else "no_tests_fit"
        ),
        "method": (
            "test_failure_probability"
            if rows and all(row[0].failure_probability is not None for row in rows.values())
            else "deterministic_dependency_heuristic"
        ),
        "budget_ms": budget_ms,
        "estimated_selected_ms": budget_ms - remaining,
        "estimated_suite_ms": estimated_suite,
        "mandatory_required_ms": mandatory_ms,
        "selected": selected,
        "omitted_count": len(rows) - len(selected),
        "unselected": [
            {"test_id": key, "name": test.name, "mandatory": test.mandatory}
            for key, (test, *_rest) in sorted(rows.items())
            if key not in selected_ids
        ],
        "confirmed_critical_coverage": sorted(covered & critical),
        "unconfirmed_critical_modules": sorted(critical - covered),
        "uncertainty": uncertainty,
        "wider_testing_recommended": bool(uncertainty),
        "estimated_wider_budget_ms": wider,
    }
