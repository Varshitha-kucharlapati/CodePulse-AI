import hashlib
import json
from collections import Counter

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert

from backend.database.models import (
    Branch,
    CIBuild,
    CodeChange,
    Commit,
    PullRequest,
    SourceFile,
    TestCase,
    TestExecution,
)
from backend.github.collect import iso, parse_date


def repository_metadata(item):
    fields = (
        "id",
        "full_name",
        "private",
        "visibility",
        "description",
        "language",
        "archived",
        "fork",
        "created_at",
        "updated_at",
        "pushed_at",
        "html_url",
        "empty",
    )
    return {key: item[key] for key in fields if key in item}


class SnapshotWriter:
    def __init__(self, session, repository):
        self.session = session
        self.scope = {"organization_id": repository.organization_id, "repository_id": repository.id}
        self.files = {}
        self.counts = Counter()

    def upsert(self, model, identity, values, *, updates=(), returning=None):
        stmt = insert(model).values(**self.scope, **identity, **values)
        columns = [*self.scope, *identity]
        if updates:
            changed = {name: getattr(stmt.excluded, name) for name in updates}
            stmt = stmt.on_conflict_do_update(
                index_elements=columns,
                set_=changed,
                where=or_(
                    *(
                        getattr(model, name).is_distinct_from(value)
                        for name, value in changed.items()
                    )
                ),
            )
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=columns)
        if returning is not None:
            value = self.session.scalar(stmt.returning(returning))
            if value is not None:
                return value
            filters = (*self.scope.items(), *identity.items())
            return self.session.scalar(
                select(returning).where(*(getattr(model, name) == value for name, value in filters))
            )
        self.session.execute(stmt)
        return None

    def file(self, path):
        if path not in self.files:
            self.files[path] = self.upsert(SourceFile, {"path": path}, {}, returning=SourceFile.id)
        return self.files[path]

    def commits(self, snapshot):
        for sha, summary in snapshot.commits.items():
            commit = summary["commit"]
            files = snapshot.commit_files.get(sha)
            values = {
                "message": commit["message"],
                "author_name": (commit.get("author") or {}).get("name"),
                "authored_at": parse_date(commit["author"]["date"]),
                "committed_at": parse_date(commit["committer"]["date"]),
                "github_files_complete": len(files) < 3000 if files is not None else None,
            }
            self.upsert(
                Commit,
                {"sha": sha},
                values,
                updates=("github_files_complete",) if files is not None else (),
            )
            self.counts["commits"] += 1
            for item in files or ():
                kind = {"removed": "deleted", "changed": "modified"}.get(item["kind"], item["kind"])
                previous = item["previous_path"]
                if kind not in {"added", "modified", "deleted", "renamed", "copied"} or (
                    kind in {"renamed", "copied"} and (not previous or previous == item["path"])
                ):
                    snapshot.issue("commit_files", "unsupported_file_change", sha)
                    continue
                identity = {"commit_sha": sha, "source_file_id": self.file(item["path"])}
                values = {
                    "previous_file_id": self.file(previous)
                    if kind in {"renamed", "copied"}
                    else None,
                    "kind": kind,
                    "additions": item["additions"],
                    "deletions": item["deletions"],
                    "patch": item["patch"],
                    "patch_state": item["patch_state"],
                }
                self.upsert(CodeChange, identity, values, updates=tuple(values))
                self.counts["changed_files"] += 1

    def branches(self, snapshot, now):
        for name, head in snapshot.branches:
            values = {"head_commit_sha": head, "deleted_at": None}
            self.upsert(Branch, {"name": name}, values, updates=tuple(values))
            self.counts["branches"] += 1
        if snapshot.sections.get("branches") == "scanned":
            self.session.execute(
                update(Branch)
                .where(
                    Branch.organization_id == self.scope["organization_id"],
                    Branch.repository_id == self.scope["repository_id"],
                    Branch.deleted_at.is_(None),
                    Branch.name.not_in([name for name, _ in snapshot.branches]),
                )
                .values(deleted_at=now)
            )

    def pulls(self, snapshot):
        for number, (raw, base, head, files) in snapshot.pulls.items():
            state = "merged" if raw.get("merged_at") else raw["state"]
            values = {
                "title": raw["title"],
                "state": state,
                "base_ref": raw["base"]["ref"],
                "head_ref": raw["head"]["ref"],
                "base_commit_sha": base,
                "head_commit_sha": head,
                "github_updated_at": parse_date(raw["updated_at"]),
                "opened_at": parse_date(raw["created_at"]),
                "closed_at": parse_date(raw.get("closed_at")),
                "github_files": {
                    "state": "unavailable"
                    if files is None
                    else "capped"
                    if len(files) >= 3000
                    else "available",
                    "base_sha": raw["base"]["sha"],
                    "head_sha": raw["head"]["sha"],
                    "files": files,
                },
            }
            self.upsert(PullRequest, {"number": number}, values, updates=tuple(values))
            self.counts["pull_requests"] += 1
            self.counts["pull_files"] += len(files or ())

    def builds(self, snapshot):
        for (run_id, attempt), (item, sha, state) in snapshot.runs.items():
            started = parse_date(item.get("run_started_at"))
            ended = parse_date(item.get("completed_at"))
            if started and ended and ended < started:
                ended = None
            fields = (
                "name",
                "workflow_id",
                "event",
                "head_branch",
                "head_sha",
                "html_url",
                "created_at",
                "updated_at",
                "run_started_at",
            )
            values = {
                "commit_sha": sha,
                "status": item["status"],
                "conclusion": item.get("conclusion"),
                "started_at": started,
                "finished_at": ended,
                "test_import_state": state,
                "github_run": {key: item.get(key) for key in fields},
            }
            build_id = self.upsert(
                CIBuild,
                {"provider": "github_actions", "external_run_id": run_id, "attempt": attempt},
                values,
                updates=tuple(values),
                returning=CIBuild.id,
            )
            self.counts["workflow_attempts"] += 1
            for artifact_id, tests in snapshot.tests.get((run_id, attempt), {}).items():
                occurrences = Counter()
                for classname, name, outcome, duration in tests:
                    signature = json.dumps(
                        [classname, name], ensure_ascii=True, separators=(",", ":")
                    )
                    test_id = self.upsert(
                        TestCase,
                        {"framework": "junit", "external_key": signature},
                        {"name": name},
                        returning=TestCase.id,
                    )
                    occurrences[signature] += 1
                    # Stable execution key across retries and partial artifact availability.
                    item_key = f"{artifact_id}:{signature}:{occurrences[signature]}"
                    index = (
                        int.from_bytes(hashlib.sha256(item_key.encode()).digest()[:8], "big")
                        % (2**63 - 1)
                        + 1
                    )
                    results = {"outcome": outcome, "duration_ms": duration}
                    self.upsert(
                        TestExecution,
                        {"build_id": build_id, "test_case_id": test_id, "attempt": index},
                        results,
                        updates=tuple(results),
                    )
                    self.counts["test_executions"] += 1

    def write(self, snapshot, now):
        self.commits(snapshot)
        self.branches(snapshot, now)
        self.pulls(snapshot)
        self.builds(snapshot)
        return dict(self.counts)


def known_data(session, repository, since):
    scope = (repository.organization_id, repository.id)
    recent_commits = set(
        session.scalars(
            select(Commit.sha)
            .where(
                Commit.organization_id == scope[0],
                Commit.repository_id == scope[1],
                Commit.github_files_complete.is_(True),
                Commit.committed_at >= since,
            )
            .order_by(Commit.committed_at.desc())
            .limit(12000)
        )
    )
    recent_commits.update(
        session.scalars(
            select(Commit.sha)
            .join(
                Branch,
                (Branch.organization_id == Commit.organization_id)
                & (Branch.repository_id == Commit.repository_id)
                & (Branch.head_commit_sha == Commit.sha),
            )
            .where(
                Commit.organization_id == scope[0],
                Commit.repository_id == scope[1],
                Commit.github_files_complete.is_(True),
                Branch.deleted_at.is_(None),
            )
            .limit(4000)
        )
    )
    branch_heads = dict(
        session.execute(
            select(Branch.name, Branch.head_commit_sha)
            .where(
                Branch.organization_id == scope[0],
                Branch.repository_id == scope[1],
                Branch.deleted_at.is_(None),
                Branch.head_commit_sha.is_not(None),
            )
            .limit(4000)
        ).all()
    )
    existing_pulls = {
        number: iso(updated)
        for number, updated in session.execute(
            select(PullRequest.number, PullRequest.github_updated_at)
            .where(
                PullRequest.organization_id == scope[0],
                PullRequest.repository_id == scope[1],
                PullRequest.github_updated_at >= since,
                PullRequest.github_files["state"].astext == "available",
            )
            .limit(10000)
        )
    }
    previous_runs = {}
    pending = set()
    for row in session.scalars(
        select(CIBuild)
        .where(
            CIBuild.organization_id == scope[0],
            CIBuild.repository_id == scope[1],
            CIBuild.provider == "github_actions",
        )
        .order_by(CIBuild.updated_at.desc())
        .limit(4000)
    ):
        if row.github_run:
            previous_runs[(row.external_run_id, row.attempt)] = (
                row.status,
                row.test_import_state,
                row.github_run["updated_at"],
                row.github_run["run_started_at"],
            )
        if row.status != "completed" and len(pending) < 100:
            pending.add(row.external_run_id)
    return recent_commits, existing_pulls, previous_runs, sorted(pending), branch_heads
