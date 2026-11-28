import json
import os
import time
from pathlib import Path
from uuid import UUID

import jwt

from backend.github.client import GitHubClient, GitHubError


def installation_client(
    http,
    organization_id: UUID,
    installation_id: int,
    *,
    repo_name=None,
    repo_id=None,
    budget=120,
    permissions=None,
):
    try:
        config = json.loads(os.getenv("GITHUB_APP_INSTALLATIONS") or "{}")
        allowed = config.get(str(organization_id), [])
        if type(allowed) is not list or installation_id not in allowed:
            raise GitHubError("installation_not_authorized", 403)
        app_id = os.environ["GITHUB_APP_ID"]
        key = Path(os.environ["GITHUB_APP_PRIVATE_KEY_FILE"]).read_bytes()
        timestamp = int(time.time())
        bearer = jwt.encode(
            {"iat": timestamp - 60, "exp": timestamp + 480, "iss": app_id}, key, algorithm="RS256"
        )
    except (OSError, ValueError, KeyError, AttributeError, jwt.PyJWTError):
        raise GitHubError("github_app_configuration") from None
    scope = {"repository_ids": [repo_id]} if repo_id else {"repositories": [repo_name]}
    bootstrap = GitHubClient(http, (organization_id, "app"), token=bearer, budget=budget)
    if permissions is None:
        permissions = {"contents": "read", "pull_requests": "read", "actions": "read"}
    payload, _ = bootstrap.request(
        "POST",
        f"/app/installations/{installation_id}/access_tokens",
        payload={**scope, "permissions": permissions},
        cache=False,
    )
    token = payload.get("token")
    if not isinstance(token, str) or not token:
        raise GitHubError("invalid_installation_token")
    client = GitHubClient(
        http,
        (organization_id, installation_id, repo_id or repo_name),
        token=token,
        budget=budget,
    )
    client.requests = bootstrap.requests
    return client
