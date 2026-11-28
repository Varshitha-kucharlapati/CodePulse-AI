import subprocess

from codepulse_deep.source import changed_lines, eligible_path, extract, rank


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def commit(repo):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "-qm",
        "test",
    )
    return git(repo, "rev-parse", "HEAD")


def test_diff_parser_keeps_only_hunk_changes():
    data = b"""diff --git a/core.py b/core.py
--- a/core.py
+++ b/core.py
@@ -1 +1 @@ 
 context
-return 1
+return 2
diff --git a/new.py b/new.py
--- /dev/null
+++ b/new.py
@@ -0,0 +1 @@
+++ actual content
"""
    assert changed_lines(data).splitlines() == ["-return 1", "+return 2", "+++ actual content"]
    assert rank("id") == rank("id") and rank("id") != rank("other")


def test_extraction_uses_only_selected_commit_and_its_first_parent(tmp_path):
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "core.autocrlf", "false")
    code = tmp_path / "app.py"
    code.write_text("raise RuntimeError('static only')\n", encoding="utf-8")
    base = commit(tmp_path)
    code.write_text("raise RuntimeError('requested')\n", encoding="utf-8")
    selected = commit(tmp_path)
    code.write_text("raise RuntimeError('future sentinel')\n", encoding="utf-8")
    commit(tmp_path)
    diff, issue = extract(tmp_path, selected)
    assert issue is None and "requested" in diff and "static only" in diff
    assert "future sentinel" not in diff
    assert extract(tmp_path, base) == (None, "first_parent_unavailable")
    assert extract(tmp_path, "a" * 40)[1] == "git_history_or_diff_unavailable"


def test_generated_and_documentation_paths_are_excluded():
    assert eligible_path("src/worker.ts")
    assert eligible_path(".github/workflows/build.yml")
    assert eligible_path("action.yml")
    assert not eligible_path("dist/build.js")
    assert not eligible_path("package-lock.json")
    assert not eligible_path("README.md")
