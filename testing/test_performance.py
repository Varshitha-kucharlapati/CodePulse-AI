from datetime import UTC, datetime, timedelta
from statistics import quantiles
from time import perf_counter

import pytest
from test_source_analysis import commit, git, write

from backend.analysis.dependencies import analyze
from backend.features import build_features
from backend.features.schema import iso
from backend.prediction.runtime import load_model
from backend.regression.engine import Candidate, Observation, optimize

NOW = datetime(2026, 11, 20, tzinfo=UTC)
SHA = "a" * 40


def prediction_row(failures):
    return build_features(
        {
            "id": "benchmark",
            "repository": "test/benchmark",
            "sha": SHA,
            "prediction_at": iso(NOW),
            "history": [
                {
                    "id": str(index),
                    "kind": "build",
                    "repository": "test/benchmark",
                    "sha": f"{index:040x}",
                    "value": failed,
                    "occurred_at": iso(NOW - timedelta(minutes=index + 60)),
                    "available_at": iso(NOW - timedelta(minutes=index + 30)),
                }
                for index, failed in enumerate(failures, 1)
            ],
        }
    )["commit"]


@pytest.mark.performance
def test_warm_native_model_latency(record_property):
    model = load_model()
    rows = [prediction_row(values) for values in ([0], [1, 1], [0, 0, 1, 0] * 10)]
    for row in rows:
        model.predict(row)
    samples = []
    for index in range(80):
        start = perf_counter()
        result = model.predict(rows[index % len(rows)])
        samples.append((perf_counter() - start) * 1000)
        assert 0 <= result["failure_probability"] <= 1
    p95 = quantiles(samples, n=100)[94]
    record_property("local_warm_inference_p95_ms", p95)
    assert p95 < 100, f"Warm inference p95 was {p95:.2f} ms"


@pytest.mark.performance
def test_test_selection_respects_budget_on_large_inventory(record_property):
    modules = [f"module_{index}" for index in range(80)]
    impact = {module: {"criticality": 0.8, "impact_score": 0.5} for module in modules}
    candidates = [
        Candidate(
            str(index),
            f"test_{index}",
            dependencies=(modules[index % 80],),
            coverage=(modules[index % 80],),
            history=(Observation(SHA, NOW - timedelta(hours=1), "passed", 100 + index % 31),),
            mandatory=index < 10,
        )
        for index in range(1500)
    ]
    start = perf_counter()
    result = optimize(candidates, NOW, impact, 45_000, 400)
    elapsed = (perf_counter() - start) * 1000
    record_property("local_1500_test_selection_ms", elapsed)
    selected = result["selected"]
    assert {row["test_id"] for row in selected if row["mandatory"]} == set(map(str, range(10)))
    assert len({row["test_id"] for row in selected}) == len(selected)
    assert 0 < result["estimated_selected_ms"] <= 45_000
    assert elapsed < 3000, f"Test selection took {elapsed:.2f} ms"


@pytest.mark.performance
def test_static_dependency_graph_on_multilevel_git_fixture(tmp_path, record_property):
    git(tmp_path, "init", "-q")
    write(tmp_path / "module0.py", "VALUE = 1\n")
    for index in range(1, 24):
        write(tmp_path / f"module{index}.py", f"import module{index - 1}\n")
    before = commit(tmp_path)
    write(tmp_path / "module0.py", "VALUE = 2\n")
    after = commit(tmp_path)
    start = perf_counter()
    graph = analyze(tmp_path, before, after)
    elapsed = (perf_counter() - start) * 1000
    record_property("local_24_module_git_graph_ms", elapsed)
    assert graph["head"]["changed"] == ["module0"]
    assert any(item["module"] == "module1" for item in graph["head"]["affected"])
    assert elapsed < 25_000, f"Dependency graph took {elapsed:.2f} ms"
