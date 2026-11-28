import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

from backend.security.process import child_environment

OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
BLOB_LIMIT = 192 * 1024


class AnalysisError(Exception):
    pass


class Git:
    def __init__(self, path: Path):
        try:
            self.path = path.resolve(strict=True)
        except OSError:
            raise AnalysisError("source_unavailable") from None
        self.deadline = monotonic() + 30
        self.env = child_environment()
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_NO_LAZY_FETCH="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_LITERAL_PATHSPECS="1",
            GIT_OPTIONAL_LOCKS="0",
            GIT_ATTR_NOSYSTEM="1",
        )

    def run(self, *args, limit=4 * 1024 * 1024):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise AnalysisError("time_limit")
        try:
            with (
                subprocess.Popen(
                    [
                        "git",
                        "-C",
                        str(self.path),
                        "-c",
                        "core.hooksPath=" + os.devnull,
                        "-c",
                        "protocol.allow=never",
                        "-c",
                        "core.fsmonitor=false",
                        "-c",
                        "log.showSignature=false",
                        "-c",
                        "safe.directory=" + self.path.as_posix(),
                        "--no-pager",
                        *args,
                    ],
                    env=self.env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ) as process,
                ThreadPoolExecutor(max_workers=1) as worker,
            ):
                deadline = monotonic() + min(remaining, 8)
                reading = worker.submit(process.stdout.read, limit + 1)
                try:
                    content = reading.result(max(0, deadline - monotonic()))
                    if len(content) > limit:
                        raise AnalysisError("git_output_limit")
                    if process.wait(max(0, deadline - monotonic())):
                        raise AnalysisError("git_object_unavailable")
                except (TimeoutError, subprocess.TimeoutExpired, AnalysisError):
                    if process.poll() is None:
                        process.kill()
                    raise
        except (TimeoutError, subprocess.TimeoutExpired):
            raise AnalysisError("time_limit") from None
        except OSError:
            raise AnalysisError("git_unavailable") from None
        return content

    def commit(self, value):
        if (
            not OID.fullmatch(value)
            or self.run("cat-file", "-t", value, limit=32).strip() != b"commit"
        ):
            raise AnalysisError("invalid_commit")
        return value

    def changes(self, base, head):
        data = self.run(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--numstat",
            "-z",
            "--find-renames",
            "-l200",
            base,
            head,
            "--",
        )
        parts = iter(data.split(b"\0"))
        for entry in parts:
            if not entry:
                break
            added, deleted, path = entry.split(b"\t", 2)
            old, new = (path, path) if path else (next(parts), next(parts))
            yield (
                old.decode("utf-8", "surrogateescape"),
                new.decode("utf-8", "surrogateescape"),
                int(added) if added != b"-" else None,
                int(deleted) if deleted != b"-" else None,
            )

    def info(self, commit, path):
        output = self.run("ls-tree", "-z", commit, "--", path, limit=8192)
        if not output:
            return None, "absent"
        mode, kind, oid = output.split(b"\t", 1)[0].split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            return None, "unsupported_git_object"
        return oid.decode("ascii"), "blob"

    def blob(self, oid):
        if not OID.fullmatch(oid):
            raise AnalysisError("invalid_git_object")
        size = int(self.run("cat-file", "-s", oid, limit=32))
        if size > BLOB_LIMIT:
            raise AnalysisError("file_size_limit")
        return self.run("cat-file", "blob", oid, limit=BLOB_LIMIT)

    def hunks(self, old, new):
        data = self.run(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--diff-algorithm=myers",
            "--unified=0",
            old,
            new,
            "--",
        )
        previous, current = [], []
        for old_start, old_count, new_start, new_count in HUNK.findall(data):
            for result, start, count in (
                (previous, old_start, old_count),
                (current, new_start, new_count),
            ):
                begin, length = int(start), int(count or b"1")
                if length:
                    result.append((begin, begin + length - 1))
        return previous, current

    def history(self, base, path):
        data = self.run(
            "log",
            "--format=%H",
            "--max-count=101",
            "--no-notes",
            "--full-history",
            base,
            "--",
            path,
            limit=8192,
        )
        count = len(data.splitlines())
        return {"prior_commits": min(count, 100), "capped": count > 100}
