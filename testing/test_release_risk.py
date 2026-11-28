from backend.release.engine import Policy, classify, diagnose


def test_release_policy_disables_unsound_probability_bands():
    policy = Policy()
    observation = {
        "successes": 1,
        "known_failure_in_build_window": False,
        "failed_tests": 0,
        "executed_tests": 12,
        "partial": False,
    }
    structure = {
        "changed": [],
        "partial": False,
        "dependency_files_changed": [],
        "dependency_changes": {},
        "affected_module_count": 0,
    }
    coverage = {"line_fraction": 0.9}
    score = {"failure_probability": 0.02, "history": {"build_count": 50}}
    assert classify(policy, score, structure, observation, coverage, False)[0] == "moderate"
    assert classify(policy, score, structure, observation, coverage, True)[0] == "low"
    assert (
        classify(policy, {}, structure, observation, coverage, True)[0] == "insufficient_evidence"
    )
    observation["known_failure_in_build_window"] = True
    assert classify(policy, {}, structure, observation, coverage, False)[0] == "high"


def test_diagnosis_ranks_changed_stack_frame_with_failed_test_link():
    build = {
        "error_inputs": [("log", 'File "pkg/core.py", line 42, in update\nValueError: redacted')],
        "failed_tests": [{"id": "test", "name": "test_update", "module": "test_core"}],
    }
    structure = {
        "changed": [{"module": "pkg.core", "path": "pkg/core.py"}],
        "tests_by_module": {"pkg.core": ["test_core"]},
    }
    result = diagnose([build], structure)
    assert result[0]["subject"] == "pkg.core"
    assert result[0]["status"] == "hypothesis"
    assert result[0]["evidence_score"] == 8
    assert result[1]["subject"] == "ValueError"
