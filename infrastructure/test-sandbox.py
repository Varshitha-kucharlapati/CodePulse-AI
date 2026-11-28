"""Container-side entry point for the offline pytest tools."""

import base64
import io
import json
import os
import resource
import stat
import subprocess
import sys
import tarfile
from importlib.metadata import version
from pathlib import Path
from platform import python_version

ARCHIVE_LIMIT = 16 * 1024 * 1024
RESULT_LIMIT = 1024 * 1024


def read_result(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as output:
        if not stat.S_ISREG(os.fstat(output.fileno()).st_mode):
            raise ValueError("Invalid result")
        result = output.read(RESULT_LIMIT + 1)
        if len(result) > RESULT_LIMIT:
            raise ValueError("Result limit")
        return result


def main():
    mode, *targets = sys.argv[1:]
    archive = sys.stdin.buffer.read(ARCHIVE_LIMIT + 1)
    if len(archive) > ARCHIVE_LIMIT:
        raise ValueError("Archive limit")
    work = Path("/tmp/work")
    work.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        count = 0
        for member in bundle:
            count += 1
            name = Path(member.name)
            if (
                count > 6000
                or name.is_absolute()
                or ".." in name.parts
                or not (member.isfile() or member.isdir())
            ):
                raise ValueError("Unsafe archive member")
            bundle.extract(member, path=work, filter="data")
    resource.setrlimit(resource.RLIMIT_FSIZE, (RESULT_LIMIT, RESULT_LIMIT))
    mode_args = (
        ["--collect-only"]
        if mode == "collect"
        else ["--junitxml=/tmp/report.xml", "-o", "junit_duration_report=call"]
    )
    with Path("/tmp/pytest.out").open("wb") as capture:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "-o",
                "junit_family=xunit1",
                *mode_args,
                "--",
                *targets,
            ],
            cwd=work,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": "/tmp",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            stdout=capture,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=170 if mode == "collect" else 280,
            check=False,
        )
    content = read_result("/tmp/pytest.out" if mode == "collect" else "/tmp/report.xml")
    coverage = read_result(work / "observed.json") if mode == "profile" else b""
    print(
        json.dumps(
            {
                "exit_code": result.returncode,
                "output": base64.b64encode(content).decode("ascii"),
                "coverage": base64.b64encode(coverage).decode("ascii"),
                "python": python_version(),
                "pytest": version("pytest"),
            }
        )
    )


if __name__ == "__main__":
    main()
