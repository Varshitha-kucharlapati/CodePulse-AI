from test_source_analysis import commit, git, write

from backend.analysis.dependencies import analyze


def test_repository_graph_and_impact(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path / "src/pkg/core.py", "class Base: pass\ndef work(): pass\n")
    write(
        tmp_path / "src/pkg/client.py",
        "from .core import Base, work as run\nclass Child(Base): pass\n"
        "def invoke(): run()\ndef dynamic(run): run()\n",
    )
    write(
        tmp_path / "tests/test_client.py",
        "from pkg.client import invoke\ndef test_it(): invoke()\n",
    )
    write(tmp_path / "a.py", "import b\n")
    write(tmp_path / "b.py", "import a\n")
    base = commit(tmp_path)
    write(tmp_path / "src/pkg/core.py", "class Base: pass\ndef work(): return 1\n")
    head = commit(tmp_path)
    result = analyze(tmp_path, base, head)["head"]
    edges = {(e["source"], e["target"], e["relation"]) for e in result["edges"]}
    assert ("pkg.client.Child", "pkg.core.Base", "inherits") in edges
    assert ("pkg.client.invoke", "pkg.core.work", "calls") in edges
    assert any(r["source"] == "pkg.client.dynamic" for r in result["unresolved"])
    assert result["changed"] == ["pkg.core"]
    assert result["circular_groups"] == [["a", "b"]]
    assert [(r["module"], r["distance"]) for r in result["affected"]] == [
        ("pkg.core", 0),
        ("pkg.client", 1),
        ("tests.test_client", 2),
    ]
    assert result["associated_tests"] == result["affected"][-1:]
    (tmp_path / "src/pkg/core.py").unlink()
    removed = analyze(tmp_path, head, commit(tmp_path))
    assert removed["head"]["changed"] == []
    assert removed["base"]["associated_tests"][0]["distance"] == 2


def test_inference_gaps_and_test_mapping(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path / "lib.py", "class Worker:\n def a(self): self.b()\n def b(self): pass\n")
    base = commit(tmp_path)
    write(tmp_path / "lib.py", "class Worker:\n def a(self): self.b()\n def b(self): return 2\n")
    write(tmp_path / "test_lib.py", "import lib\n")
    write(tmp_path / "invalid.py", "def ???")
    result = analyze(tmp_path, base, commit(tmp_path))["head"]
    assert {
        "source": "lib.Worker.a",
        "target": "lib.Worker.b",
        "relation": "calls",
        "confidence": "inferred",
    } in result["edges"]
    assert result["tests_by_module"]["lib"] == ["test_lib"]
    assert result["gaps"] == [{"path": "invalid.py", "reason": "invalid_or_deep_syntax"}]


def test_unresolved_import_in_package_does_not_create_self_cycle(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path / "pkg/__init__.py", "")
    base = commit(tmp_path)
    write(tmp_path / "pkg/__init__.py", "from . import dynamic_export\n")
    head = commit(tmp_path)
    graph = analyze(tmp_path, base, head)["head"]
    assert graph["circular_groups"] == []
    assert graph["unresolved"][0]["expression"] == "pkg.dynamic_export"
