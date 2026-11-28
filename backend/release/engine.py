"""Transparent release policy and evidence-ranked diagnostic hypotheses."""

import re
from collections import defaultdict

from pydantic import BaseModel, Field, model_validator

POLICY_VERSION = "release-risk/1"
ERROR = re.compile(
    r"\b(?:[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)|"
    r"ModuleNotFoundError|ImportError|TimeoutError)\b"
)
FRAME = re.compile(r"""File ["']([^"'\r\n]+\.py)["'], line (\d{1,8})(?:, in (\w+))?""")


class Policy(BaseModel):
    low_probability: float = Field(default=0.05, ge=0, le=1)
    high_probability: float = Field(default=0.13668432578422138, ge=0, le=1)
    criticality: float = Field(default=0.2, ge=0, le=1)
    affected_module_limit: int = Field(default=10, ge=1)
    minimum_line_coverage: float = Field(default=0.8, gt=0, le=1)
    minimum_history: int = Field(default=10, ge=1)

    @model_validator(mode="after")
    def thresholds(self):
        if self.low_probability >= self.high_probability:
            raise ValueError("Low threshold must be below high threshold")
        return self


def classify(policy, prediction, structural, ci, coverage, thresholds_supported):
    flags = []
    probability = prediction.get("failure_probability")
    warnings = prediction.get("uncertainty", {}).get("warnings", [])
    historical = prediction.get("history", {})
    if structural is None:
        flags.append("change_analysis_unavailable")
    else:
        if structural["partial"]:
            flags.append("change_analysis_partial")
        if any(m["criticality"] >= policy.criticality for m in structural["changed"]):
            flags.append("critical_module_changed")
        if structural["dependency_files_changed"] or structural["dependency_changes"]:
            flags.append("dependency_changed")
        if structural["affected_module_count"] >= policy.affected_module_limit:
            flags.append("wide_dependency_impact")
    if coverage is None:
        flags.append("line_coverage_unavailable")
    elif coverage["line_fraction"] < policy.minimum_line_coverage:
        flags.append("line_coverage_below_target")
    if not ci["successes"]:
        flags.append("completed_success_unavailable")
    if not ci["executed_tests"] or ci["partial"]:
        flags.append("test_results_incomplete")
    if historical.get("build_count", 0) < policy.minimum_history:
        flags.append("limited_verified_history")
    if ci["known_failure_in_build_window"] or ci["failed_tests"]:
        return "high", ["observed_ci_failure", *flags]
    if probability is None:
        return "insufficient_evidence", ["ci_probability_unavailable", *flags]
    if not thresholds_supported:
        flags.append("probability_bands_lack_historical_support")
        return ("moderate" if ci["successes"] else "insufficient_evidence"), flags
    if probability >= policy.high_probability:
        return "high", ["probability_at_or_above_high_threshold", *flags]
    if probability >= policy.low_probability:
        flags.append("probability_at_or_above_low_threshold")
    if "near_decision_threshold" in warnings or "missing_inputs_influence_score" in warnings:
        flags.append("prediction_uncertain")
    if not ci["successes"] and historical.get("build_count", 0) < policy.minimum_history:
        return "insufficient_evidence", flags
    return ("moderate" if flags else "low"), flags


def diagnose(builds, structural):
    modules = structural["changed"] if structural else []
    test_links = structural["tests_by_module"] if structural else {}
    candidates = defaultdict(list)
    for build in builds:
        for source, text in build["error_inputs"]:
            for error in sorted(set(ERROR.findall(text))):
                candidates[("error_signature", error)].append(
                    (3, "error_signature_observed", source)
                )
            for file, line, function in FRAME.findall(text):
                normalized = file.replace(chr(92), "/")
                for module in modules:
                    path = module["path"]
                    if normalized == path or normalized.endswith("/" + path):
                        candidates[("changed_module", module["module"])].append(
                            (5, f"stack_frame:{path}:{line}:{function}", source)
                        )
        for test in build["failed_tests"]:
            if test["module"]:
                for module, tests in test_links.items():
                    if test["module"] in tests and any(m["module"] == module for m in modules):
                        candidates[("changed_module", module)].append(
                            (3, "failed_test_static_dependency", test["id"])
                        )
            candidates[("failed_test", test["name"])].append((2, "failed_test_report", test["id"]))
    ranked = []
    for (kind, subject), evidence in candidates.items():
        deduplicated = sorted(set(evidence))
        # Repeated log or test evidence cannot increase a signal type without bound.
        groups = {reason.split(":")[0]: points for points, reason, _ in deduplicated}
        ranked.append(
            {
                "kind": kind,
                "subject": subject,
                "status": "hypothesis",
                "evidence_score": sum(groups.values()),
                "evidence": [
                    {"signal": reason, "source_id": source}
                    for _, reason, source in deduplicated[:15]
                ],
            }
        )
    return sorted(ranked, key=lambda row: (-row["evidence_score"], row["kind"], row["subject"]))[
        :20
    ]


def recommended_actions(category, reasons, structural, similar, hypotheses):
    actions = []
    if category != "low":
        actions.append("Run additional regression tests for changed modules and their consumers.")
    if any(
        signal["signal"].startswith("stack_frame:")
        for item in hypotheses
        for signal in item["evidence"]
    ):
        actions.append(
            "Review the functions in the cited stack frames and reproduce the failing test."
        )
    elif structural and structural["changed"]:
        actions.append("Review affected functions and reproduce any failing tests linked to them.")
    if structural and ("dependency_changed" in reasons or "wide_dependency_impact" in reasons):
        actions.append("Investigate changed imports, dependencies and their affected consumers.")
    if similar:
        actions.append("Review the cited historical failed builds for recurring errors or tests.")
    if category in {"high", "insufficient_evidence"}:
        actions.append("Request manual release approval after reviewing the available evidence.")
    return actions
