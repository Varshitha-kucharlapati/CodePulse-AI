from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote

from backend.github.artifacts import junit_tests
from backend.github.client import GitHubError

STOP = {"request_budget", "time_budget", "rate_limited", "temporary_upstream"}
MAX_FILES = 3000
PATCH_LIMIT = 64 * 1024


def parse_date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def iso(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def file_change(item):
    patch = item.get("patch")
    return {
        "path": item["filename"],
        "kind": item["status"],
        "previous_path": item.get("previous_filename"),
        "additions": item["additions"],
        "deletions": item["deletions"],
        "patch": patch[:PATCH_LIMIT] if patch is not None else None,
        "patch_state": "unavailable"
        if patch is None
        else "truncated"
        if len(patch) > PATCH_LIMIT
        else "available",
    }


@dataclass
class Snapshot:
    metadata: dict
    branches: list = field(default_factory=list)
    commits: dict = field(default_factory=dict)
    commit_files: dict = field(default_factory=dict)
    pulls: dict = field(default_factory=dict)
    runs: dict = field(default_factory=dict)
    tests: dict = field(default_factory=dict)
    sections: dict = field(default_factory=dict)
    issues: Counter = field(default_factory=Counter)
    examples: list = field(default_factory=list)
    retry_after: int | None = None

    def issue(self, section, code, reference=None, status=None):
        self.issues[f"{section}:{code}"] += 1
        if len(self.examples) < 30:
            self.examples.append(
                {"section": section, "code": code, "reference": reference, "status": status}
            )

    def error(self, section, error, reference=None):
        self.issue(section, error.code, reference, error.status)
        if error.retry_after:
            self.retry_after = max(self.retry_after or 0, error.retry_after)


class Collector:
    def __init__(self, client, metadata, *, complete_commits, known_pulls, known_runs):
        self.client = client
        self.snapshot = Snapshot(metadata)
        self.root = f"/repositories/{metadata['id']}"
        self.complete_commits = complete_commits
        self.known_pulls = known_pulls
        self.known_runs = known_runs
        self.unavailable_commits = set()
        self.patch_bytes = 0
        self.file_count = 0
        self.test_count = 0

    def section(self, name, operation, *args):
        try:
            operation(*args)
        except GitHubError as error:
            self.snapshot.sections[name] = "partial"
            self.snapshot.error(name, error)
        else:
            self.snapshot.sections[name] = "scanned"

    def store_files(self, files, section, reference):
        entries = []
        for raw in files:
            self.file_count += 1
            if self.file_count > 10000:
                raise GitHubError("file_budget")
            change = file_change(raw)
            patch = change["patch"]
            if patch is not None:
                self.patch_bytes += len(patch.encode("utf-8"))
                if self.patch_bytes > 16 * 1024 * 1024:
                    raise GitHubError("patch_budget")
            if change["patch_state"] != "available":
                self.snapshot.issue(section, "patch_" + change["patch_state"], reference)
            entries.append(change)
        if len(entries) >= MAX_FILES:
            self.snapshot.issue(section, "github_file_cap", reference)
        return entries

    def ensure_commit(self, sha, section):
        if not sha or sha in self.unavailable_commits:
            return None
        if sha in self.complete_commits or sha in self.snapshot.commit_files:
            return sha
        if sha in self.snapshot.commits:
            return sha
        path = f"{self.root}/commits/{quote(sha, safe='')}"
        try:
            info, next_url = self.client.request("GET", path, params={"per_page": 100})
        except GitHubError as error:
            if error.code in STOP:
                raise
            self.snapshot.error(section, error, sha)
            self.unavailable_commits.add(sha)
            return None
        self.snapshot.commits[sha] = info
        files = list(info.get("files", []))
        try:
            while next_url and len(files) < MAX_FILES:
                page, next_url = self.client.request("GET", next_url)
                files.extend(page["files"])
            self.snapshot.commit_files[sha] = self.store_files(
                files[:MAX_FILES], "commit_files", sha
            )
        except GitHubError as error:
            self.snapshot.error("commit_files", error, sha)
            if error.code in STOP or error.code in {"file_budget", "patch_budget"}:
                raise
        return sha

    def collect_commits(self, since, until, previous_heads):
        try:
            for branch in self.client.pages(self.root + "/branches"):
                head = branch["commit"]["sha"]
                self.snapshot.branches.append(
                    (branch["name"], self.ensure_commit(head, "branches"))
                )
        except GitHubError as error:
            self.snapshot.sections["branches"] = "partial"
            if error.status != 409:
                raise
            self.snapshot.error("branches", error)
        else:
            self.snapshot.sections["branches"] = "scanned"
        for name, head in self.snapshot.branches:
            if head and previous_heads.get(name) == head:
                continue
            try:
                for item in self.client.pages(
                    self.root + "/commits", sha=name, since=iso(since), until=iso(until)
                ):
                    sha = item["sha"]
                    if self.ensure_commit(sha, "commits") is None:
                        self.snapshot.commits.setdefault(sha, item)
            except GitHubError as error:
                if error.status != 409:
                    raise
                self.snapshot.error("commits", error)

    def collect_pulls(self, since, until):
        for item in self.client.pages(
            self.root + "/pulls", state="all", sort="updated", direction="desc"
        ):
            updated = parse_date(item["updated_at"])
            if updated < since:
                break
            if updated > until:
                continue
            number = item["number"]
            if self.known_pulls.get(number) == item["updated_at"]:
                continue
            base = self.ensure_commit(item["base"]["sha"], "pulls")
            head = self.ensure_commit(item["head"]["sha"], "pulls")
            self.snapshot.pulls[number] = (item, base, head, None)
            try:
                files = self.store_files(
                    self.client.pages(f"{self.root}/pulls/{number}/files"), "pull_files", number
                )
            except GitHubError as error:
                if error.code in STOP or error.code in {"file_budget", "patch_budget"}:
                    raise
                self.snapshot.error("pull_files", error, number)
            else:
                self.snapshot.pulls[number] = (item, base, head, files)

    def workflow_windows(self, since, until):
        path = self.root + "/actions/runs"
        start, end = int(since.timestamp()), int(until.timestamp())
        windows = [(start, end)]
        while windows:
            low, high = windows.pop()
            created = (
                f"{iso(datetime.fromtimestamp(low, UTC))}..{iso(datetime.fromtimestamp(high, UTC))}"
            )
            probe = self.client.get(path, created=created, per_page=1)
            if probe["total_count"] >= 1000 and low < high:
                middle = (low + high) // 2
                windows.extend(((low, middle), (middle + 1, high)))
            else:
                if probe["total_count"] >= 1000:
                    self.snapshot.issue("workflows", "github_workflow_cap")
                if probe["total_count"] == 1:
                    yield from probe["workflow_runs"]
                elif probe["total_count"]:
                    yield from self.client.pages(path, key="workflow_runs", created=created)

    def collect_workflows(self, since, until, pending):
        seen = set()
        for run in self.workflow_windows(since, until):
            seen.add(str(run["id"]))
            self.collect_run(run)
        for external_id in pending:
            if external_id in seen:
                continue
            try:
                self.collect_run(self.client.get(f"{self.root}/actions/runs/{external_id}"))
            except GitHubError as error:
                if error.code in STOP:
                    raise
                self.snapshot.error("workflows", error, external_id)

    def collect_run(self, run):
        run_id = str(run["id"])
        newest = run.get("run_attempt") or 1
        base = f"{self.root}/actions/runs/{run_id}"
        attempts = {}
        download = set()
        for attempt in range(newest, max(newest - 24, 0), -1):
            key = (run_id, attempt)
            known = self.known_runs.get(key)
            if (
                known
                and known[0] == "completed"
                and known[1] in {"imported", "expired", "unsupported"}
            ):
                if attempt != newest or known[2] == run["updated_at"]:
                    attempts[attempt] = parse_date(known[3])
                    continue
            try:
                item = run if attempt == newest else self.client.get(f"{base}/attempts/{attempt}")
            except GitHubError as error:
                if error.code in STOP:
                    raise
                self.snapshot.error("workflow_attempts", error, f"{run_id}:{attempt}")
                continue
            attempts[attempt] = parse_date(item.get("run_started_at"))
            sha = self.ensure_commit(item["head_sha"], "workflows")
            state = "pending" if item["status"] != "completed" else "unavailable"
            self.snapshot.runs[key] = (item, sha, state)
            if state != "pending":
                download.add(attempt)
        if newest > 24:
            self.snapshot.issue("workflow_attempts", "attempt_budget", run_id)
        if download:
            self.collect_artifacts(base, run_id, attempts, download)

    def collect_artifacts(self, base, run_id, attempts, download):
        results, states = {}, {attempt: set() for attempt in download}
        ambiguous = False
        try:
            for artifact in self.client.pages(base + "/artifacts", key="artifacts"):
                created = parse_date(artifact.get("created_at"))
                matching = [
                    number
                    for number, started in attempts.items()
                    if created and started and started <= created
                ]
                if not matching and len(attempts) != 1:
                    ambiguous = True
                    continue
                number = max(matching) if matching else next(iter(attempts))
                if number not in download:
                    continue
                state = states[number]
                if artifact["expired"]:
                    state.add("expired")
                    self.snapshot.issue("tests", "artifact_expired", artifact["id"])
                    continue
                try:
                    data = self.client.artifact(
                        f"{self.root}/actions/artifacts/{artifact['id']}/zip"
                    )
                    tests = junit_tests(data)
                    if self.test_count + len(tests) > 5000:
                        raise GitHubError("test_budget")
                    self.test_count += len(tests)
                except GitHubError as error:
                    state.add("unavailable")
                    self.snapshot.error("tests", error, artifact["id"])
                    if error.code in STOP:
                        raise
                    continue
                if tests:
                    state.add("imported")
                    results[(number, artifact["id"])] = tests
                else:
                    state.add("unsupported")
                    self.snapshot.issue("tests", "no_junit_in_artifact", artifact["id"])
        except GitHubError as error:
            self.snapshot.error("tests", error, run_id)
            for state in states.values():
                state.add("unavailable")
            if error.code in STOP:
                self.finish_artifacts(run_id, results, states, ambiguous)
                raise
        self.finish_artifacts(run_id, results, states, ambiguous)

    def finish_artifacts(self, run_id, results, states, ambiguous):
        for (number, artifact_id), tests in results.items():
            self.snapshot.tests.setdefault((run_id, number), {})[artifact_id] = tests
        for number, flags in states.items():
            key = (run_id, number)
            item, sha, _ = self.snapshot.runs[key]
            if ambiguous:
                flags.add("unavailable")
                self.snapshot.issue("tests", "artifact_attempt_ambiguous", run_id)
            if not flags:
                self.snapshot.issue("tests", "no_artifacts", f"{run_id}:{number}")
            state = next(
                (v for v in ("unavailable", "imported", "expired", "unsupported") if v in flags),
                "no_artifacts",
            )
            self.snapshot.runs[key] = (item, sha, state)
