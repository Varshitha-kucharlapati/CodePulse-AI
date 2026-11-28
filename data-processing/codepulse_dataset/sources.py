import csv
import gzip
import json
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from zipfile import ZipFile

from codepulse_dataset.capture import git
from codepulse_dataset.io import hash_file, iso, repository, sha, utc, write_json

BUG_REVISION = "11c5f1eea954a42132cfd06bf257766a7963e0fd"
TRAVIS_URL = "https://ndownloader.figshare.com/files/34303124"
BUG_URL = f"https://codeload.github.com/soarsmu/BugsInPy/zip/{BUG_REVISION}"
ACTIONS_ARCHIVE_URL = (
    "https://data.mendeley.com/public-files/datasets/mggwn7rj9f/files/"
    "19b6dd3d-d6cc-4965-b6f5-afda17583e18/file_downloaded"
)


def fetch_file(path, url, checksum, algorithm):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and hash_file(path, algorithm) == checksum:
        return
    temporary = path.with_suffix(path.suffix + ".part")
    with urlopen(
        Request(url, headers={"User-Agent": "CodePulse-Dataset/1"}), timeout=90
    ) as response:
        with temporary.open("wb") as stream:
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
    if hash_file(temporary, algorithm) != checksum:
        raise ValueError(f"Checksum mismatch for {path.name}")
    temporary.replace(path)


def fetch_archives(raw, config):
    fetch_file(
        raw / "final-2017-01-25.csv.gz", TRAVIS_URL, "5d359345fecf0bf47be6edb10b5aae58", "md5"
    )
    fetch_file(raw / "bugsinpy.zip", BUG_URL, config["bugsinpy_sha256"], "sha256")
    fetch_file(
        raw / "mendeley.csv",
        ACTIONS_ARCHIVE_URL,
        "b6a89418e39e6144f4ac71496256474c7bc27651e099557fe074d7798da1e73e",
        "sha256",
    )


def csv_rows(path, required):
    csv.field_size_limit(16 * 1024 * 1024)
    opener = gzip.open if path.suffix == ".gz" else Path.open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if not set(required).issubset(rows.fieldnames or []):
            raise ValueError(f"{path.name}: unexpected source schema")
        yield from enumerate(rows, start=2)


def build_record(source, repo, build_id, commit, prediction, observed, outcome, reference, path):
    if not build_id or len(build_id) > 100:
        raise ValueError("invalid_build_identity")
    if observed < prediction:
        raise ValueError("outcome_before_prediction")
    return {
        "source": source,
        "repository": repo,
        "source_record": build_id,
        "sha": sha(commit),
        "prediction_at": iso(prediction),
        "available_at": iso(observed),
        "target": outcome,
        "provenance": {"input": path, "locator": reference},
    }


def travis_rows(path, config, dropped):
    required = (
        "gh_project_name",
        "tr_build_id",
        "tr_original_commit",
        "git_trigger_commit",
        "tr_status",
        "gh_build_started_at",
    )
    start = utc(config["travis_start"])
    stop = utc(config["travis_stop"])
    observed = utc(config["travis_archive_available"])
    statuses = {"passed": 0, "failed": 1}
    for index, row in csv_rows(path, required):
        repo = str(row["gh_project_name"] or "").lower()
        if repo not in config["travis_repositories"]:
            continue
        try:
            timestamp = utc(row["gh_build_started_at"], naive_utc=True)
            if not start <= timestamp < stop:
                continue
            outcome = row["tr_status"]
            if outcome not in statuses:
                dropped[f"travis:excluded_status:{outcome or 'missing'}"] += 1
                continue
            if sha(row["tr_original_commit"]) != sha(row["git_trigger_commit"]):
                raise ValueError("virtual_or_mismatched_built_commit")
            yield build_record(
                "travistorrent",
                repo,
                str(row["tr_build_id"] or "").strip(),
                row["tr_original_commit"],
                timestamp,
                observed,
                statuses[outcome],
                f"CSV record {index}",
                path.name,
            )
        except ValueError as exc:
            dropped[f"travis:{exc}"] += 1


def integral_id(value):
    value = str(value or "").strip()
    if not re.fullmatch(r"[0-9]+(?:\.0+)?", value) or int(value.partition(".")[0]) < 1:
        raise ValueError("invalid_run_identity")
    return str(int(value.partition(".")[0]))


def actions_row(item, repo, path, reference, dropped):
    try:
        if item["status"] != "completed" or item["conclusion"] not in ("success", "failure"):
            dropped[f"actions:excluded_status:{item['conclusion'] or item['status']}"] += 1
            return None
        run_id = integral_id(item["id"])
        attempt = integral_id(item.get("run_attempt"))
        start = utc(item["run_started_at"])
        if start < utc(item["created_at"]):
            raise ValueError("run_start_before_creation")
        return build_record(
            "github_actions",
            repo,
            f"{run_id}:{attempt}",
            item["head_sha"],
            start,
            utc(item["updated_at"]),
            int(item["conclusion"] == "failure"),
            reference,
            path,
        )
    except (KeyError, ValueError) as exc:
        dropped[f"actions:{exc}"] += 1
        return None


def actions_archive(path, config, dropped):
    required = (
        "repo",
        "run_id",
        "run_attempt",
        "status",
        "conclusion",
        "head_sha",
        "commit_sha",
        "created_at",
        "run_started_at",
        "updated_at",
    )
    start, stop = utc(config["actions_start"]), utc(config["actions_stop"])
    for index, row in csv_rows(path, required):
        repo = str(row["repo"] or "").lower()
        if repo not in config["actions_repositories"]:
            continue
        try:
            if not start <= utc(row["created_at"]) < stop:
                continue
            if sha(row["commit_sha"]) != sha(row["head_sha"]):
                raise ValueError("commit_sha_mismatch")
        except ValueError as exc:
            dropped[f"actions:{exc}"] += 1
            continue
        record = actions_row(
            {**row, "id": row["run_id"]},
            repo,
            path.name,
            f"CSV record {index}",
            dropped,
        )
        if record:
            yield record


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def github_url(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == "api.github.com"


def github_runs(repo, start, stop, output):
    repo = repository(repo)
    start, stop = iso(utc(start)), iso(utc(stop))
    if utc(start) >= utc(stop):
        raise ValueError("Invalid GitHub date window")
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "CodePulse-Dataset/1",
    }
    if token := os.getenv("CODEPULSE_DATASET_GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{repo}/actions/runs?" + urlencode(
        {"created": f"{start}..{stop}", "per_page": 100}
    )
    result = []
    seen = set()
    opener = build_opener(NoRedirect())
    while url:
        if not github_url(url) or url in seen:
            raise ValueError("GitHub pagination path rejected")
        seen.add(url)
        for number in range(3):
            try:
                with opener.open(Request(url, headers=headers), timeout=40) as response:
                    body, links = json.load(response), response.headers.get("Link", "")
                break
            except HTTPError as exc:
                if exc.code in (403, 429):
                    delay = exc.headers.get("Retry-After") or exc.headers.get("X-RateLimit-Reset")
                    raise ValueError(
                        f"GitHub refused or rate-limited collection ({exc.code}); retry "
                        f"header={delay}"
                    ) from None
                if exc.code not in (500, 502, 503, 504) or number == 2:
                    raise
                time.sleep(2**number)
        if body["total_count"] >= 1000:
            raise ValueError("GitHub window reaches the 1000-run cap; use smaller windows")
        for run in body["workflow_runs"]:
            if run.get("repository", {}).get("private") is not False:
                raise ValueError("This collector only accepts public GitHub repositories")
            if repository(run["repository"]["full_name"]) != repo:
                raise ValueError("GitHub repository identity mismatch")
            result.append(
                {
                    key: run.get(key)
                    for key in (
                        "id",
                        "run_attempt",
                        "head_sha",
                        "status",
                        "conclusion",
                        "created_at",
                        "run_started_at",
                        "updated_at",
                    )
                }
            )
        url = next(
            (
                part.split(">", 1)[0].strip()[1:]
                for part in links.split(",")
                if 'rel="next"' in part
            ),
            None,
        )
    write_json(
        output,
        {
            "kind": "github_rest",
            "repository": repo,
            "revision": "2022-11-28",
            "since": start,
            "until": stop,
            "runs": result,
        },
    )


def assignments(raw):
    values = {}
    for line in raw.decode("utf-8").splitlines():
        key, marker, value = line.partition("=")
        if marker:
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def benchmark(path, dropped):
    with ZipFile(path) as archive:
        for entry in sorted(archive.namelist()):
            parts = entry.split("/")
            if (
                len(parts) != 6
                or parts[1] != "projects"
                or parts[3] != "bugs"
                or parts[-1] != "bug.info"
            ):
                continue
            project, bug_id = parts[2], parts[4]
            try:
                if not safe_project(project):
                    raise ValueError("invalid_project")
                info = benchmark_metadata(archive, entry)
                project_info = benchmark_metadata(archive, "/".join(parts[:3]) + "/project.info")
                repo = repository(project_info["github_url"])
                buggy, fixed = sha(info["buggy_commit_id"]), sha(info["fixed_commit_id"])
                if buggy == fixed or not bug_id.isdigit():
                    raise ValueError("invalid_bug_pair")
                yield {
                    "project": project,
                    "repository": repo,
                    "pair_id": f"{project}:{bug_id}",
                    "buggy_sha": buggy,
                    "fixed_sha": fixed,
                    "provenance": {"input": path.name, "locator": "/".join(parts[1:])},
                }
            except (KeyError, ValueError) as exc:
                dropped[f"bugsinpy:{exc}"] += 1


def safe_project(name):
    return (
        0 < len(name) <= 100
        and name not in {".", ".."}
        and all(
            character.isascii() and (character.isalnum() or character in "._-")
            for character in name
        )
    )


def benchmark_metadata(archive, entry):
    info = archive.getinfo(entry)
    limit = 64 * 1024
    if info.file_size > limit:
        raise ValueError("metadata_limit")
    with archive.open(info) as content:
        value = content.read(limit + 1)
    if len(value) > limit:
        raise ValueError("metadata_limit")
    return assignments(value)


def commit_evidence(catalog, clones, output):
    records = {}
    root = clones.resolve()
    for project in sorted({row["project"] for row in catalog}):
        if not safe_project(project):
            raise ValueError("Invalid benchmark project")
        checkout = (root / project).resolve()
        git_dir = checkout / ".git"
        if not checkout.is_relative_to(root) or git_dir.is_symlink() or not git_dir.is_dir():
            continue
        pairs = [row for row in catalog if row["project"] == project]
        repo = repository(git(checkout, "remote", "get-url", "origin").removesuffix(".git"))
        if {row["repository"] for row in pairs} != {repo}:
            raise ValueError(f"Unexpected origin for {project}")
        dates = {}
        for line in git(checkout, "log", "--all", "--format=%H%x09%cI%x09%P").splitlines():
            commit, timestamp, *parents = line.split("\t")
            dates[commit] = (iso(utc(timestamp)), parents[0].split() if parents else [])
        for pair in pairs:
            for key in ("buggy_sha", "fixed_sha"):
                commit = pair[key]
                if commit not in dates:
                    continue
                timestamp, parents = dates[commit]
                prior = dates.get(parents[0]) if parents else None
                records[f"{repo}:{commit}"] = {
                    "committed_at": timestamp,
                    "first_parent": {"sha": parents[0], "committed_at": prior[0]}
                    if prior
                    else None,
                }
    write_json(output, records)
