import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.request import urlopen

from backend.security.process import child_environment
from codepulse_deep.embedding import MODEL, REVISION, digest

ROOT = Path(__file__).resolve().parents[1]
REPOSITORIES = ("actions/cache", "actions/setup-node", "actions/setup-python", "pallets/flask")


def download(checkpoint):
    manifest = json.loads((ROOT / "codeberta-checkpoint.json").read_text(encoding="utf-8"))
    checkpoint.mkdir(parents=True, exist_ok=True)
    for name, expected in manifest["sha256"].items():
        path = checkpoint / name
        if path.is_file() and digest(path) == expected:
            continue
        staging = path.with_suffix(path.suffix + ".part")
        with (
            urlopen(
                f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}", timeout=120
            ) as response,
            staging.open("wb") as output,
        ):
            shutil.copyfileobj(response, output, 1024 * 1024)
        if digest(staging) != expected:
            raise ValueError(f"Checkpoint checksum mismatch for {name}")
        staging.replace(path)


def mirrors(destination):
    env = child_environment() | {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    for name in REPOSITORIES:
        path = destination / name
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "git",
                "-c",
                "protocol.allow=never",
                "-c",
                "protocol.https.allow=always",
                "-c",
                "http.followRedirects=false",
                "clone",
                "--quiet",
                "--mirror",
                "--",
                f"https://github.com/{name}.git",
                str(path),
            ],
            check=True,
            timeout=900,
            env=env,
        )


def main():
    parser = argparse.ArgumentParser(
        description="Fetch the pinned encoder and public Git object stores"
    )
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--repositories", type=Path, required=True)
    args = parser.parse_args()
    download(args.checkpoint)
    mirrors(args.repositories)


if __name__ == "__main__":
    main()
