from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from backend.auth.organizations import normalized_role
from backend.database.models import GitHubInstallation, Repository
from backend.database.services import AuditService
from backend.database.session import organization_session
from backend.github.client import GitHubClient, GitHubError, make_http
from backend.github.collect import Collector, iso, parse_date
from backend.github.credentials import installation_client
from backend.github.store import SnapshotWriter, known_data, repository_metadata

SECTIONS = ("commits", "pulls", "workflows")
SYNC_ROLES = {"developer", "engineering_manager", "administrator"}


def check_role(session, allowed):
    if normalized_role(session.info["role"]) not in allowed:
        raise PermissionError("GitHub integration permission required")


def github_client(http, org, owner, name, installation, *, repo_id=None, budget=60):
    if installation:
        return installation_client(
            http,
            org,
            installation,
            repo_name=name,
            repo_id=repo_id,
            budget=budget,
        )
    return GitHubClient(http, (org, "public", repo_id or f"{owner}/{name}".lower()), budget=budget)


def validate_metadata(metadata, installation):
    if metadata["private"] and not installation:
        raise GitHubError("private_repository_requires_installation", 403)
    if metadata.get("disabled"):
        raise GitHubError("repository_disabled", 403)
    return metadata


def connect(engine, organization_id, actor_id, owner, name, installation_id=None):
    with organization_session(engine, organization_id, actor_id) as session:
        check_role(session, {"administrator"})
    with make_http() as http:
        client = github_client(http, organization_id, owner, name, installation_id, budget=10)
        item = validate_metadata(client.get(f"/repos/{owner}/{name}"), installation_id)
    try:
        with organization_session(engine, organization_id, actor_id) as session:
            check_role(session, {"administrator"})
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 519))"),
                {"key": f"{organization_id}:{item['id']}"},
            )
            repo = session.scalar(
                select(Repository)
                .where(
                    Repository.organization_id == organization_id,
                    Repository.github_repository_id == item["id"],
                )
                .with_for_update()
            )
            local_installation = None
            if installation_id:
                local_installation = session.scalar(
                    select(GitHubInstallation).where(
                        GitHubInstallation.organization_id == organization_id,
                        GitHubInstallation.github_installation_id == installation_id,
                    )
                )
                if local_installation is None:
                    local_installation = GitHubInstallation(
                        organization_id=organization_id,
                        github_installation_id=installation_id,
                        account_login=item["owner"]["login"],
                    )
                    session.add(local_installation)
                    session.flush()
            if repo is None:
                repo = Repository(
                    organization_id=organization_id,
                    github_repository_id=item["id"],
                    owner=item["owner"]["login"],
                    name=item["name"],
                )
                session.add(repo)
            if local_installation:
                repo.installation_id = local_installation.id
            repo.owner = item["owner"]["login"]
            repo.name = item["name"]
            repo.default_branch = item.get("default_branch")
            repo.github_metadata = repository_metadata(item)
            session.flush()
            AuditService(session).record(
                "github.connected",
                "repository",
                repo.id,
                details={
                    "github_repository_id": item["id"],
                    "installation": bool(repo.installation_id),
                },
            )
            return summarize(repo)
    except IntegrityError:
        raise GitHubError("installation_or_repository_conflict", 409) from None


def get_repository(session, organization_id, repository_id, *, lock=False):
    query = select(Repository).where(
        Repository.organization_id == organization_id,
        Repository.id == repository_id,
    )
    if lock:
        query = query.with_for_update()
    row = session.scalar(query)
    if row is None or row.github_metadata is None:
        raise GitHubError("repository_not_connected", 404)
    return row


def summarize(repo):
    return {
        "id": repo.id,
        "owner": repo.owner,
        "name": repo.name,
        "default_branch": repo.default_branch,
        "github": repo.github_metadata,
        "sync": (repo.github_sync or {}).get("report"),
    }


def collect_and_save(
    engine,
    organization_id: UUID,
    actor_id: UUID,
    repository_id: UUID,
    *,
    since=None,
    until=None,
    budget=48,
):
    started = datetime.now(UTC)
    end = min(until or started, started)
    initial = since or started - timedelta(days=30)
    with organization_session(engine, organization_id, actor_id) as session:
        check_role(session, SYNC_ROLES)
        repo = get_repository(session, organization_id, repository_id)
        state = repo.github_sync or {}
        cursors = state.get("cursors", {})
        lower = {
            name: min(
                end,
                since
                or (
                    parse_date(cursors[name]) - timedelta(days=7 if name == "workflows" else 1)
                    if name in cursors
                    else initial
                ),
            )
            for name in SECTIONS
        }
        if initial > end:
            raise GitHubError("invalid_history_window", 422)
        if until is not None and since is None:
            raise GitHubError("historical_start_required", 422)
        installation = (
            session.get(GitHubInstallation, repo.installation_id) if repo.installation_id else None
        )
        if repo.installation_id and installation is None:
            raise GitHubError("installation_not_authorized", 403)
        if installation and installation.suspended_at:
            raise GitHubError("installation_suspended", 403)
        owner, name, remote_id = repo.owner, repo.name, repo.github_repository_id
        installation_id = installation.github_installation_id if installation else None
        known_commits, known_pulls, known_runs, pending, branch_heads = known_data(
            session, repo, min(lower.values())
        )

    with make_http() as http:
        client = github_client(
            http, organization_id, owner, name, installation_id, repo_id=remote_id, budget=budget
        )
        item = validate_metadata(client.get(f"/repositories/{remote_id}"), installation_id)
        if item["id"] != remote_id:
            raise GitHubError("repository_identity_changed", 409)
        collector = Collector(
            client,
            item,
            complete_commits=known_commits,
            known_pulls=known_pulls,
            known_runs=known_runs,
        )
        # Reserve budget for each dataset even when the commit or pull request history is large.
        client.budget = max(client.requests + 1, budget * 50 // 100)
        collector.section(
            "commits",
            collector.collect_commits,
            lower["commits"],
            end,
            branch_heads if since is None and "commits" in cursors else {},
        )
        client.budget = max(client.requests + 1, budget * 75 // 100)
        collector.section("pulls", collector.collect_pulls, lower["pulls"], end)
        client.budget = budget
        collector.section(
            "workflows",
            collector.collect_workflows,
            lower["workflows"],
            end,
            pending if until is None else (),
        )
        snapshot = collector.snapshot
        request_count, cache_hits = client.requests, client.cache_hits

    with organization_session(engine, organization_id, actor_id) as session:
        check_role(session, SYNC_ROLES)
        repo = get_repository(session, organization_id, repository_id, lock=True)
        if (repo.github_sync or {}) != state or repo.installation_id != (
            installation.id if installation else None
        ):
            raise GitHubError("concurrent_sync", 409)
        repo.owner, repo.name = item["owner"]["login"], item["name"]
        repo.default_branch = item.get("default_branch")
        repo.github_metadata = repository_metadata(item)
        counts = SnapshotWriter(session, repo).write(snapshot, started)
        next_cursors = dict(cursors)
        if since is None:
            for section in SECTIONS:
                if snapshot.sections.get(section) == "scanned":
                    next_cursors[section] = iso(started)
        report = {
            "status": "partial"
            if snapshot.issues or "partial" in snapshot.sections.values()
            else "complete",
            "started_at": started.isoformat(),
            "until": iso(end),
            "since": {section: iso(value) for section, value in lower.items()},
            "sections": snapshot.sections,
            "counts": counts,
            "issues": dict(snapshot.issues),
            "examples": snapshot.examples,
            "requests": request_count,
            "cache_hits": cache_hits,
            "retry_after": snapshot.retry_after,
        }
        repo.github_sync = {"cursors": next_cursors, "report": report}
        AuditService(session).record(
            "github.synchronized",
            "repository",
            repo.id,
            details={"status": report["status"], "counts": counts},
        )
        return report


def synchronize(engine, organization_id, actor_id, repository_id, **options):
    with engine.connect() as connection:
        params = {"key": f"{organization_id}:{repository_id}"}
        acquired = connection.scalar(
            text("SELECT pg_try_advisory_lock(hashtextextended(:key, 135))"), params
        )
        connection.commit()
        if not acquired:
            raise GitHubError("concurrent_sync", 409)
        try:
            return collect_and_save(engine, organization_id, actor_id, repository_id, **options)
        finally:
            try:
                connection.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:key, 135))"), params
                )
                connection.commit()
            except BaseException:
                connection.invalidate()
                raise
