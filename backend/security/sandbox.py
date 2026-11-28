"""Host-side controller for offline pytest. Repository bytes enter through stdin only."""

import base64
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import uuid4

from backend.analysis.git import Git
from backend.security.process import child_environment

IMAGE = "codepulse-test-sandbox:py312"
ARCHIVE_LIMIT = 16 * 1024 * 1024
OUTPUT_LIMIT = 3 * 1024 * 1024
DOCKER = (
    "docker",
    "--host",
    "npipe:////./pipe/dockerDesktopLinuxEngine"
    if os.name == "nt"
    else "unix:///var/run/docker.sock",
)


class SandboxError(ValueError):
    pass


@dataclass(frozen=True)
class SandboxResult:
    status: int
    output: bytes
    coverage: bytes
    python: str
    pytest: str


def validate_targets(targets):
    if (
        not targets
        or len(targets) > 100
        or any(
            not isinstance(target, str)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. /-]{0,511}", target)
            or any(part in {"", ".", ".."} for part in target.split("/"))
            or PurePosixPath(target).is_absolute()
            for target in targets
        )
    ):
        raise SandboxError("Specify relative pytest files or directories")


def sandbox_command(name, mode, targets):
    validate_targets(targets)
    if mode not in {"collect", "run", "profile"}:
        raise SandboxError("Invalid sandbox operation")
    return [
        *DOCKER,
        "run",
        "--rm",
        "--interactive",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=96m",
        "--user=65532:65532",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges=true",
        "--memory=384m",
        "--memory-swap=384m",
        "--cpus=1",
        "--pids-limit=64",
        "--ulimit=nofile=256:256",
        "--log-driver=none",
        IMAGE,
        mode,
        *targets,
    ]


def committed_snapshot(repo):
    git = Git(repo)
    commit = git.commit(git.run("rev-parse", "--verify", "HEAD").decode("ascii").strip())
    tree = git.run("rev-parse", "--verify", commit + "^{tree}").decode("ascii").strip()
    return commit, tree, git.run("archive", "--format=tar", commit, limit=ARCHIVE_LIMIT)


def exchange(command, snapshot, timeout):
    def write(stream):
        try:
            with stream:
                stream.write(snapshot)
        except BrokenPipeError:
            pass

    with (
        subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_environment(),
        ) as process,
        ThreadPoolExecutor(max_workers=2) as threads,
    ):
        threads.submit(write, process.stdin)
        output = threads.submit(process.stdout.read, OUTPUT_LIMIT + 1)
        try:
            data = output.result(timeout)
            if len(data) > OUTPUT_LIMIT:
                raise TimeoutError
            return process.wait(timeout=2), data
        except (TimeoutError, subprocess.TimeoutExpired):
            process.kill()
            raise


def pytest_in_container(snapshot, mode, targets):
    name = "codepulse-test-" + uuid4().hex
    command = sandbox_command(name, mode, targets)
    try:
        status, output = exchange(command, snapshot, 185 if mode == "collect" else 300)
    except (TimeoutError, subprocess.TimeoutExpired):
        try:
            subprocess.run(
                [*DOCKER, "rm", "--force", name],
                env=child_environment(),
                timeout=12,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise SandboxError("Isolated pytest exceeded its time or output limit") from None
    except OSError:
        raise SandboxError("A local Docker runner is required") from None
    if status:
        raise SandboxError("Isolated pytest failed. Check the local sandbox image and Docker.")
    try:
        response = json.loads(output)
        status = response["exit_code"]
        content = base64.b64decode(response["output"], validate=True)
        coverage = base64.b64decode(response["coverage"], validate=True)
        if type(status) is not int or status not in (0, 1):
            raise ValueError("Invalid pytest status")
        python, pytest = response["python"], response["pytest"]
        if any(not re.fullmatch(r"\d+\.\d+\.\d+", value) for value in (python, pytest)):
            raise ValueError("Invalid sandbox runtime version")
    except (ValueError, KeyError, TypeError):
        raise SandboxError("Isolated pytest returned an invalid report") from None
    return SandboxResult(status, content, coverage, python, pytest)
