import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})$")
REPOSITORY = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+$")


def sha(value):
    value = str(value or "").strip().lower()
    if not SHA.fullmatch(value):
        raise ValueError("invalid_sha")
    return value


def repository(value):
    value = str(value or "").strip().lower().removeprefix("https://github.com/").rstrip("/")
    if not REPOSITORY.fullmatch(value) or value.rsplit("/", 1)[-1] in {".", ".."}:
        raise ValueError("invalid_repository")
    return value


def utc(value, *, naive_utc=False):
    if not value:
        raise ValueError("missing_timestamp")
    try:
        result = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("invalid_timestamp") from exc
    if result.tzinfo is None:
        if not naive_utc:
            raise ValueError("timezone_required")
        result = result.replace(tzinfo=UTC)
    return result.astimezone(UTC)


def iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def hash_file(path, algorithm="sha256"):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def stable(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).write_text(
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(stable(row) + "\n")
