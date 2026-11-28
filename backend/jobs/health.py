"""Report whether this worker has completed a recent queue poll."""

import os
from pathlib import Path
from time import time


def mark(path: Path):
    path.touch()


def healthy(path: Path, max_age: int) -> bool:
    try:
        # Filesystem and process clocks may differ slightly just after a touch.
        return -1 <= time() - path.stat().st_mtime <= max_age
    except OSError:
        return False


if __name__ == "__main__":
    heartbeat = Path(os.environ["CODEPULSE_WORKER_HEARTBEAT"])
    raise SystemExit(
        0 if healthy(heartbeat, int(os.getenv("CODEPULSE_WORKER_STALE_SECONDS", "900"))) else 1
    )
