import hashlib
from pathlib import PurePosixPath

from backend.analysis.git import AnalysisError, Git

SUFFIXES = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".sh",
    ".go",
    ".java",
    ".rs",
    ".c",
    ".cpp",
    ".rb",
    ".php",
    ".cs",
}
BLOCKED = {"dist", "vendor", "node_modules", "build", "generated"}
DIFF_BYTES = 48 * 1024
TEXT_LIMIT = 6000


def rank(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def eligible_path(path):
    name = PurePosixPath(path)
    if set(name.parts) & BLOCKED:
        return False
    if name.name in {"action.yml", "action.yaml", "package.json", "pyproject.toml"}:
        return True
    return name.suffix in SUFFIXES or (
        name.parts[:2] == (".github", "workflows") and name.suffix in {".yaml", ".yml"}
    )


def changed_lines(data):
    lines = []
    inside = False
    for line in data.decode("utf-8", errors="replace").splitlines():
        if line.startswith("diff --git "):
            inside = False
        elif line.startswith("@@ "):
            inside = True
        elif inside and line.startswith(("+", "-")) and len(line) <= 500:
            lines.append(line)
    return "\n".join(lines)[:TEXT_LIMIT].strip()


def extract(repository, sha):
    if not repository.is_dir():
        return None, "repository_unavailable"
    git = Git(repository)
    try:
        git.commit(sha)
        ancestry = git.run("rev-list", "--parents", "-n", "1", sha, "--", limit=8192).split()
        if len(ancestry) < 2:
            return None, "first_parent_unavailable"
        parent = ancestry[1].decode("ascii")
        paths = git.run(
            "diff",
            "--name-only",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "-z",
            parent,
            sha,
            "--",
        ).split(b"\0")
        paths = [path.decode("utf-8", "surrogateescape") for path in paths if path]
        paths = sorted(path for path in paths if eligible_path(path))
        if not paths:
            return None, "no_eligible_code_change"
        text = changed_lines(
            git.run(
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--no-color",
                "--unified=0",
                parent,
                sha,
                "--",
                *paths[:8],
                limit=DIFF_BYTES,
            )
        )
        return (text, None) if text else (None, "no_text_diff")
    except (AnalysisError, UnicodeError):
        return None, "git_history_or_diff_unavailable"
