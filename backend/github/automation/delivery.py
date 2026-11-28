"""GitHub App delivery validation and repository-scoped acceptance."""

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, select, text
from sqlalchemy.dialects.postgresql import insert

from backend.database.models import GitHubDelivery, GitHubInstallation, Repository
from backend.features.schema import valid_sha

MAX_BODY = 2 * 1024 * 1024


@dataclass(frozen=True)
class Event:
    installation: int
    repository: int
    event: str
    ref: str
    base: str | None
    head: str
    pull: int | None = None

    def identity(self):
        value = json.dumps((self.event, self.ref, self.base, self.head, self.pull))
        return hashlib.sha256(value.encode()).hexdigest()


def positive(value):
    return type(value) is int and 0 < value < 2**63


def parse_event(event, data):
    if not isinstance(data, dict):
        raise ValueError("invalid_webhook_payload")
    repo = data.get("repository")
    installation = data.get("installation")
    if not isinstance(repo, dict) or not isinstance(installation, dict):
        return None
    installation_id, repo_id = installation.get("id"), repo.get("id")
    if not positive(installation_id) or not positive(repo_id):
        return None
    if event == "push":
        ref = data.get("ref")
        if data.get("deleted") or not isinstance(ref, str) or not ref.startswith("refs/heads/"):
            return None
        if len(ref) > 1024:
            raise ValueError("invalid_webhook_ref")
        base, head = data.get("before"), data.get("after")
        if not valid_sha(base) or not valid_sha(head) or not head.strip("0"):
            raise ValueError("invalid_webhook_commit")
        return Event(installation_id, repo_id, event, ref, base if base.strip("0") else None, head)
    if event == "pull_request" and data.get("action") in {
        "opened",
        "reopened",
        "synchronize",
        "ready_for_review",
    }:
        pull, number = data.get("pull_request"), data.get("number")
        if not isinstance(pull, dict) or not positive(number):
            raise ValueError("invalid_webhook_pull")
        base, head = pull.get("base"), pull.get("head")
        if not isinstance(base, dict) or not isinstance(head, dict):
            raise ValueError("invalid_webhook_commit")
        # Check runs are attached to a SHA in the authorized repository.
        if any(
            not isinstance(side.get("repo"), dict) or side["repo"].get("id") != repo_id
            for side in (base, head)
        ):
            return None
        if not valid_sha(base.get("sha")) or not valid_sha(head.get("sha")):
            raise ValueError("invalid_webhook_commit")
        return Event(installation_id, repo_id, event, "", base["sha"], head["sha"], number)
    return None


def valid_signature(body, signature, secret):
    if not signature or len(signature) != 71 or not signature.isascii():
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def authorized_installation(organization, installation):
    try:
        mapping = json.loads(os.getenv("GITHUB_APP_INSTALLATIONS") or "{}")
        allowed = mapping.get(str(organization), [])
        return isinstance(allowed, list) and any(
            positive(item) and item == installation for item in allowed
        )
    except (ValueError, AttributeError):
        return False


def accept(engine, delivery: UUID, event: Event):
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL ROLE codepulse_automation"))
        rows = connection.execute(
            select(Repository.organization_id, Repository.id)
            .join(
                GitHubInstallation,
                and_(
                    Repository.organization_id == GitHubInstallation.organization_id,
                    Repository.installation_id == GitHubInstallation.id,
                ),
            )
            .where(
                Repository.github_repository_id == event.repository,
                GitHubInstallation.github_installation_id == event.installation,
                GitHubInstallation.suspended_at.is_(None),
            )
        ).all()
        candidates = [
            row for row in rows if authorized_installation(row.organization_id, event.installation)
        ]
        if len(candidates) != 1:
            return
        org, repo = candidates[0]
        connection.execute(
            insert(GitHubDelivery)
            .values(
                organization_id=org,
                repository_id=repo,
                installation_number=event.installation,
                delivery_uuid=delivery,
                event_key=event.identity(),
                event=event.event,
                base_sha=event.base,
                head_sha=event.head,
                pull_number=event.pull,
            )
            .on_conflict_do_nothing()
        )
