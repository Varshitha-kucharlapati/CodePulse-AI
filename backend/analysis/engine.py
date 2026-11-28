import json
from pathlib import Path, PurePosixPath

from backend.analysis.git import AnalysisError, Git
from backend.analysis.metrics import python_metrics

VERSION = "python-ast-radon-1"
FILE_LIMIT = 60
RESULT_BUDGET = 2 * 1024 * 1024


def test_path(path):
    name = PurePosixPath(path)
    return name.suffix.lower() == ".py" and (
        bool({"test", "tests"}.intersection(name.parts[:-1]))
        or name.name.startswith("test_")
        or name.name.endswith("_test.py")
        or name.name == "conftest.py"
    )


def public_path(path):
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def touched(record, ranges):
    return any(
        first <= record["end_line"] and last >= record["start_line"] for first, last in ranges
    )


def changed_blocks(before, after, key, deleted, added):
    if any(item["status"] not in {"absent", "analyzed"} for item in (before, after)):
        return None
    old, new = before.get(key, {}), after.get(key, {})
    results = []
    for identity in sorted(old.keys() | new.keys()):
        if identity not in old:
            change = "added"
        elif identity not in new:
            change = "removed"
        elif touched(old[identity], deleted) or touched(new[identity], added):
            change = "modified"
        else:
            continue
        results.append(
            {
                "id": identity,
                "change": change,
                "previous": old.get(identity),
                "current": new.get(identity),
            }
        )
    return results


def side(git, oid, status, path):
    if status != "blob":
        return {"status": status}
    if PurePosixPath(path).suffix.lower() != ".py":
        return {"status": "unsupported_file_type"}
    try:
        return python_metrics(git.blob(oid))
    except AnalysisError as exc:
        return {"status": str(exc)}


def file_result(git, base, head, change):
    old_path, new_path, added, deleted = change
    result = {
        "previous_path": public_path(old_path),
        "path": public_path(new_path),
        "renamed": old_path != new_path,
        "test_file": test_path(old_path) or test_path(new_path),
        "added_lines": added,
        "deleted_lines": deleted,
        "churn": added + deleted if added is not None else None,
        "history": None,
        "changed_functions": None,
        "changed_exception_blocks": None,
    }
    if added is None:
        return result | {"previous": {"status": "binary"}, "current": {"status": "binary"}}
    if all(PurePosixPath(path).suffix.lower() != ".py" for path in (old_path, new_path)):
        return result | {
            "previous": {"status": "unsupported_file_type"},
            "current": {"status": "unsupported_file_type"},
        }
    old, old_status = git.info(base, old_path)
    new, new_status = git.info(head, new_path)
    before, after = side(git, old, old_status, old_path), side(git, new, new_status, new_path)
    result.update(previous=before, current=after)
    result["history"] = git.history(base, old_path)
    ranges = ([], [])
    if before["status"] == after["status"] == "analyzed" and old != new:
        ranges = git.hunks(old, new)
    result["changed_functions"] = changed_blocks(before, after, "functions", *ranges)
    result["changed_exception_blocks"] = changed_blocks(before, after, "exception_blocks", *ranges)
    if all(item["status"] in {"analyzed", "absent"} for item in (before, after)):
        previous_dependencies = {value["dependency"] for value in before.get("imports", [])}
        current_dependencies = {value["dependency"] for value in after.get("imports", [])}
        result["dependency_changes"] = {
            "added": sorted(current_dependencies - previous_dependencies),
            "removed": sorted(previous_dependencies - current_dependencies),
        }
    return result


def compare(path: Path, base: str, head: str):
    git = Git(path)
    git.commit(base)
    git.commit(head)
    result = {
        "version": VERSION,
        "base_sha": base,
        "head_sha": head,
        "status": "complete",
        "limits": {"max_files": FILE_LIMIT},
        "issues": [],
        "summary": None,
        "files": [],
    }
    try:
        changes = sorted(
            git.changes(base, head),
            key=lambda row: (
                not any(PurePosixPath(path).suffix.lower() == ".py" for path in row[:2]),
                row[1],
            ),
        )
    except AnalysisError as exc:
        result.update(status="partial", issues=[str(exc)])
        return result
    result["summary"] = {
        "changed_files": len(changes),
        "test_files_modified": sum(any(test_path(p) for p in row[:2]) for row in changes),
        "binary_files": sum(row[2] is None for row in changes),
        "added_lines": sum(row[2] or 0 for row in changes),
        "deleted_lines": sum(row[3] or 0 for row in changes),
        "churn": sum((row[2] or 0) + (row[3] or 0) for row in changes),
    }
    if len(changes) > FILE_LIMIT:
        result["issues"].append("file_count_limit")
    size = 0
    for change in changes[:FILE_LIMIT]:
        try:
            entry = file_result(git, base, head, change)
        except (AnalysisError, UnicodeError) as exc:
            result["issues"].append(
                str(exc) if isinstance(exc, AnalysisError) else "unsupported_path_encoding"
            )
            break
        size += len(json.dumps(entry))
        if size > RESULT_BUDGET:
            result["issues"].append("result_size_limit")
            break
        result["files"].append(entry)
    skipped = {
        "invalid_syntax",
        "invalid_encoding",
        "structure_limit",
        "metric_limit",
        "file_size_limit",
        "time_limit",
        "git_object_unavailable",
        "git_output_limit",
        "git_unavailable",
    }
    if any(
        item[side]["status"] in skipped
        for item in result["files"]
        for side in ("previous", "current")
    ):
        result["issues"].append("python_metrics_incomplete")
    result["issues"] = sorted(set(result["issues"]))
    if result["issues"]:
        result["status"] = "partial"
    return result
