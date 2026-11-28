"""Materialize immutable Git objects without checking out or executing the repository."""

import base64
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.analysis.git import AnalysisError, Git
from backend.analysis.service import repository_path
from backend.features.schema import valid_sha
from backend.github.client import GitHubError
from backend.security.process import child_environment

FULL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}/[A-Za-z0-9_.-]{1,100}\Z")


@contextmanager
def source_objects(job, full_name, token):
    revisions = [sha for sha in (job["base_sha"], job["head_sha"]) if sha]
    if not revisions or not all(valid_sha(sha) for sha in revisions):
        raise GitHubError("invalid_webhook_commit")
    try:
        local = repository_path(job["organization_id"], job["repository_id"])
        git = Git(local)
        for sha in revisions:
            git.commit(sha)
    except AnalysisError:
        local = None
    if local is not None:
        yield local
        return

    if not FULL_NAME.fullmatch(full_name) or full_name.rsplit("/", 1)[-1] in {".", ".."}:
        raise GitHubError("invalid_repository_identity")
    remote = f"https://github.com/{full_name}.git"
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    env = child_environment()
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": f"http.{remote}.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {auth}",
            "GIT_CONFIG_KEY_1": "http.followRedirects",
            "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_KEY_2": "credential.helper",
            "GIT_CONFIG_VALUE_2": "",
        }
    )
    with TemporaryDirectory(prefix="codepulse-github-") as directory:
        path = Path(directory)
        for arguments in (
            ["init", "--bare", "--template=", "."],
            [
                "-c",
                "protocol.allow=never",
                "-c",
                "protocol.https.allow=always",
                "fetch",
                "--no-tags",
                "--depth=1",
                "--no-recurse-submodules",
                "--",
                remote,
                *revisions,
            ],
        ):
            try:
                outcome = subprocess.run(
                    ["git", *arguments],
                    cwd=path,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=55,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                raise GitHubError("source_fetch_failed") from None
            if outcome.returncode:
                raise GitHubError("source_fetch_failed")
        git = Git(path)
        for sha in revisions:
            git.commit(sha)
        yield path
