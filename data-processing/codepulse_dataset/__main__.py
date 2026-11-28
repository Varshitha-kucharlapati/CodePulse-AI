import argparse
import itertools
import json
import tempfile
from collections import Counter
from pathlib import Path

from codepulse_dataset.capture import capture
from codepulse_dataset.io import hash_file, read_json, repository, write_json, write_rows
from codepulse_dataset.prepare import (
    ci_features,
    dedup_builds,
    defect_rows,
    load_experiments,
    recommendation_rows,
)
from codepulse_dataset.report import analysis, markdown
from codepulse_dataset.sources import (
    ACTIONS_ARCHIVE_URL,
    BUG_REVISION,
    BUG_URL,
    TRAVIS_URL,
    actions_archive,
    actions_row,
    benchmark,
    commit_evidence,
    fetch_archives,
    github_runs,
    travis_rows,
)
from codepulse_dataset.splits import assign
from codepulse_dataset.validation import validate

MODULE = Path(__file__).resolve().parents[1]


def verify_inputs(raw, config, frozen):
    records = {
        raw / "final-2017-01-25.csv.gz": (TRAVIS_URL, "md5", "5d359345fecf0bf47be6edb10b5aae58"),
        raw / "mendeley.csv": (
            ACTIONS_ARCHIVE_URL,
            "sha256",
            "b6a89418e39e6144f4ac71496256474c7bc27651e099557fe074d7798da1e73e",
        ),
        raw / "bugsinpy.zip": (BUG_URL, "sha256", config["bugsinpy_sha256"]),
    }
    manifest = {}
    for path, (url, algorithm, digest) in records.items():
        if hash_file(path, algorithm) != digest:
            raise ValueError(f"{path.name}: checksum mismatch")
        manifest[path.name] = {"sha256": hash_file(path), "url": url, "bytes": path.stat().st_size}
    for path in sorted(frozen.rglob("*")):
        if path.is_file():
            manifest[path.relative_to(frozen).as_posix()] = {
                "sha256": hash_file(path),
                "bytes": path.stat().st_size,
            }
    return manifest


def direct_actions(frozen, dropped):
    for path in sorted((frozen / "github").glob("*.json")):
        document = read_json(path)
        if document.get("kind") != "github_rest" or document.get("revision") != "2022-11-28":
            raise ValueError(f"{path.name}: GitHub snapshot metadata invalid")
        for item in document["runs"]:
            row = actions_row(
                item, repository(document["repository"]), path.name, str(item.get("id")), dropped
            )
            if row:
                yield row


def build(args, config):
    manifest = verify_inputs(args.raw, config, args.inputs)
    dropped = Counter()
    observed = dedup_builds(
        itertools.chain(
            travis_rows(args.raw / "final-2017-01-25.csv.gz", config, dropped),
            actions_archive(args.raw / "mendeley.csv", config, dropped),
            direct_actions(args.inputs, dropped),
        ),
        dropped,
    )
    limits = Counter()
    sampled = []
    for row in observed:
        repo = row["repository"]
        if row["source"] == "travistorrent":
            if limits[repo] >= config["travis_limit_per_repository"]:
                dropped["travis:outside_reference_sample"] += 1
                continue
            limits[repo] += 1
        sampled.append(row)
    observed = sampled
    index = {(row["source"], row["repository"], row["source_record"]): row for row in observed}
    controlled, runs = load_experiments(args.inputs / "controlled", dropped, index)
    catalog = list(benchmark(args.raw / "bugsinpy.zip", dropped))
    evidence = read_json(args.inputs / "bugsinpy-commit-evidence.json")
    tasks = {
        "ci": ci_features(dedup_builds(itertools.chain(observed, controlled), dropped)),
        "defect": defect_rows(catalog, evidence, dropped),
        "test": recommendation_rows(runs, dropped),
    }
    folds = {}
    for task, rows in tasks.items():
        validate(task, rows)
        folds[task] = {
            plan: assign(rows, config["splits"][task], cross_repository=cross)
            for plan, cross in (("chronological", False), ("cross_repository", True))
        }
    report = analysis(tasks, folds, dropped, catalog)
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        staging = Path(folder)
        for task, rows in tasks.items():
            write_rows(staging / f"{task}.jsonl", rows)
            for plan, memberships in folds[task].items():
                write_rows(staging / f"{task}.{plan}.jsonl", memberships)
        write_rows(staging / "defect-catalog.jsonl", catalog)
        write_json(staging / "analysis.json", report)
        (staging / "analysis.md").write_text(markdown(report), encoding="utf-8", newline="\n")
        write_json(
            staging / "manifest.json",
            {
                "dataset_schema_version": 1,
                "pipeline_sha256": {
                    file.name: hash_file(file)
                    for file in sorted(Path(__file__).parent.glob("*.py"))
                },
                "config_sha256": hash_file(args.config),
                "inputs": manifest,
                "bugsinpy_revision": BUG_REVISION,
                "outputs": {path.name: hash_file(path) for path in sorted(staging.iterdir())},
            },
        )
        for path in sorted(
            staging.iterdir(), key=lambda path: (path.name == "manifest.json", path.name)
        ):
            path.replace(args.output / path.name)
    print("Dataset rows:", ", ".join(f"{task}={len(rows)}" for task, rows in tasks.items()))


def verify_release(directory):
    manifest = read_json(directory / "manifest.json")
    if manifest.get("dataset_schema_version") != 1:
        raise ValueError("Unsupported dataset schema")
    for name, expected in manifest["outputs"].items():
        if Path(name).name != name or hash_file(directory / name) != expected:
            raise ValueError(f"Output integrity check failed for {name}")
    for task in ("ci", "defect", "test"):
        with (directory / f"{task}.jsonl").open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        validate(task, rows)
    print("Release checksums and schemas verified")


def main():
    parser = argparse.ArgumentParser(description="Reproducible CodePulse failure datasets")
    parser.add_argument("--config", type=Path, default=MODULE / "reference-config.json")
    parser.add_argument("--raw", type=Path, default=Path(".dataset-work/raw"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch")
    verify = sub.add_parser("verify")
    verify.add_argument("--output", type=Path, required=True)
    run = sub.add_parser("build")
    run.add_argument("--inputs", type=Path, default=MODULE / "reference-inputs")
    run.add_argument("--output", type=Path, required=True)
    repos = sub.add_parser("bug-evidence")
    repos.add_argument("--clones", type=Path, required=True)
    repos.add_argument("--output", type=Path, required=True)
    github = sub.add_parser("github")
    github.add_argument("--repository", required=True)
    github.add_argument("--since", required=True)
    github.add_argument("--until", required=True)
    github.add_argument("--output", type=Path, required=True)
    pytest_capture = sub.add_parser("pytest")
    pytest_capture.add_argument("--checkout", type=Path, required=True)
    pytest_capture.add_argument("--repository", required=True)
    pytest_capture.add_argument("--authorization", required=True)
    pytest_capture.add_argument("--output", type=Path, required=True)
    pytest_capture.add_argument("targets", nargs="+")
    args = parser.parse_args()
    config = read_json(args.config)
    if args.command == "fetch":
        fetch_archives(args.raw, config)
    elif args.command == "build":
        build(args, config)
    elif args.command == "verify":
        verify_release(args.output)
    elif args.command == "bug-evidence":
        pairs = list(benchmark(args.raw / "bugsinpy.zip", Counter()))
        commit_evidence(pairs, args.clones, args.output)
    elif args.command == "github":
        github_runs(args.repository, args.since, args.until, args.output)
    else:
        print(
            capture(args.checkout, args.output, args.repository, args.authorization, args.targets)
        )


if __name__ == "__main__":
    main()
