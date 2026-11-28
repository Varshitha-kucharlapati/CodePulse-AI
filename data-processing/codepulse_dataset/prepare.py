import math
from collections import Counter, defaultdict, deque
from datetime import timedelta
from pathlib import Path
from xml.etree import ElementTree

from codepulse_dataset.io import hash_file, iso, read_json, repository, sha, utc
from codepulse_dataset.sources import build_record


def dedup_builds(rows, dropped):
    accepted = {}
    rejected = set()
    fields = ("sha", "prediction_at", "available_at", "target")
    for row in rows:
        key = (row["source"], row["repository"], row["source_record"])
        if key in rejected:
            continue
        prior = accepted.get(key)
        if prior is None:
            accepted[key] = row
        elif all(row[field] == prior[field] for field in fields):
            dropped["ci:duplicate_build_or_job"] += 1
        else:
            dropped["ci:conflicting_build_evidence"] += 1
            rejected.add(key)
            del accepted[key]
    for key, row in accepted.items():
        row["id"] = "/".join(key)
    return sorted(accepted.values(), key=lambda row: (utc(row["prediction_at"]), row["id"]))


def ci_features(builds):
    groups = defaultdict(list)
    for row in builds:
        groups[row["source"], row["repository"]].append(row)
    for group in groups.values():
        observations = iter(sorted(group, key=lambda row: (utc(row["available_at"]), row["id"])))
        upcoming = next(observations, None)
        window = deque()
        count_by_sha, fail_by_sha = Counter(), Counter()
        failures = 0
        for row in group:
            cutoff = utc(row["prediction_at"])
            lower = cutoff - timedelta(days=30)
            while upcoming is not None and utc(upcoming["available_at"]) < cutoff:
                window.append(upcoming)
                count_by_sha[upcoming["sha"]] += 1
                fail_by_sha[upcoming["sha"]] += upcoming["target"]
                failures += upcoming["target"]
                upcoming = next(observations, None)
            while window and utc(window[0]["available_at"]) < lower:
                item = window.popleft()
                count_by_sha[item["sha"]] -= 1
                fail_by_sha[item["sha"]] -= item["target"]
                failures -= item["target"]
            n = len(window) - count_by_sha[row["sha"]]
            f = failures - fail_by_sha[row["sha"]]
            latest = next(
                (item["available_at"] for item in reversed(window) if item["sha"] != row["sha"]),
                None,
            )
            row["feature_observed_at"] = latest
            row["features"] = {
                "prior_completed_30d": n,
                "prior_failure_rate_30d": round(f / n, 8) if n else None,
            }
    return builds


def defect_rows(catalog, evidence, dropped):
    observations = []
    pairs = set()
    for pair in catalog:
        repo = pair["repository"]
        buggy, fixed = pair["buggy_sha"], pair["fixed_sha"]
        pair["usable"] = False
        key = (repo, buggy, fixed)
        if key in pairs:
            dropped["defect:duplicate_pair"] += 1
            continue
        pairs.add(key)
        before, after = (evidence.get(f"{repo}:{commit}") for commit in (buggy, fixed))
        if not before or not after:
            dropped["defect:missing_commit_evidence"] += 1
            continue
        fix_time = utc(after["committed_at"])
        if fix_time <= utc(before["committed_at"]):
            dropped["defect:nonchronological_pair"] += 1
            continue
        pair["usable"] = True
        for commit, data, label in ((buggy, before, 1), (fixed, after, 0)):
            prediction = utc(data["committed_at"])
            parent = data["first_parent"]
            parent_time = utc(parent["committed_at"]) if parent else None
            safe = bool(parent_time and parent_time < prediction)
            observations.append(
                {
                    "id": f"bugsinpy/{pair['pair_id']}/{label}",
                    "source": "bugsinpy",
                    "source_record": pair["pair_id"],
                    "repository": repo,
                    "sha": commit,
                    "prediction_at": iso(prediction),
                    "available_at": iso(fix_time),
                    "target": label,
                    "pair_id": pair["pair_id"],
                    "paired_sha": fixed if label else buggy,
                    "feature_observed_at": iso(parent_time) if safe else None,
                    "features": {
                        "first_parent_age_hours": round(
                            (prediction - parent_time).total_seconds() / 3600, 8
                        )
                        if safe
                        else None
                    },
                    "provenance": {**pair["provenance"], "commit_evidence": f"{repo}:{commit}"},
                }
            )
    return sorted(observations, key=lambda row: (utc(row["prediction_at"]), row["id"]))


def junit(path, candidates, dropped):
    xml = path.read_bytes()
    if len(xml) > 32 * 1024 * 1024 or b"<!DOCTYPE" in xml.upper() or b"\x00" in xml:
        raise ValueError("unsafe_junit")
    root = ElementTree.fromstring(xml)
    cases = []
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] != "testcase" or not node.get("name"):
            continue
        classname, name = node.get("classname", ""), node.attrib["name"]
        parts = classname.split(".")
        identities = []
        for split in range(1, len(parts) + 1):
            identities.append("/".join(parts[:split]) + ".py::" + "::".join([*parts[split:], name]))
        matches = [identity for identity in identities if identity in candidates]
        if len(matches) > 1:
            dropped["tests:ambiguous_candidate_identity"] += 1
            continue
        identity = matches[0] if matches else f"{classname}::{name}"
        flags = {child.tag.rsplit("}", 1)[-1] for child in node}
        outcome = next(
            (
                value
                for flag, value in (
                    ("error", "error"),
                    ("failure", "failure"),
                    ("skipped", "skipped"),
                )
                if flag in flags
            ),
            "passed",
        )
        try:
            duration = float(node.get("time", "nan"))
        except ValueError:
            duration = math.nan
        cases.append(
            (
                identity,
                outcome,
                round(duration * 1000)
                if math.isfinite(duration) and 0 <= duration <= 86400
                else None,
            )
        )
    if not cases:
        raise ValueError("no_junit_test_cases")
    return cases


def load_experiments(directory, dropped, builds_by_identity):
    builds, runs, seen = [], [], set()
    for path in sorted(directory.glob("*.json")):
        meta = read_json(path)
        if meta.get("classification") != "real":
            dropped["controlled:synthetic_or_unclassified"] += 1
            continue
        kind = meta.get("kind")
        if kind not in ("controlled_pytest", "github_actions_junit") or not meta.get(
            "authorization"
        ):
            raise ValueError(f"{path.name}: invalid authorized capture metadata")
        attachment = Path(meta["junit_file"])
        if attachment.name != str(attachment) or attachment.suffix != ".xml":
            raise ValueError("invalid_junit_path")
        artifact = directory / attachment
        if hash_file(artifact) != meta["sha256"]:
            raise ValueError(f"{path.name}: JUnit checksum mismatch")
        repo, commit = repository(meta["repository"]), sha(meta["sha"])
        identity = str(meta["run_id"])
        if (kind, repo, identity) in seen:
            raise ValueError(f"{path.name}: duplicate experiment")
        seen.add((kind, repo, identity))
        start, observed = utc(meta["started_at"]), utc(meta["observed_at"])
        candidates = set(meta.get("candidates", []))
        if candidates and (
            utc(meta["candidates_at"]) >= start
            or not all(isinstance(item, str) and item for item in candidates)
        ):
            raise ValueError("candidate_roster_not_known_before_prediction")
        cases = junit(artifact, candidates, dropped)
        if kind == "controlled_pytest":
            code = meta["exit_code"]
            if (
                type(code) is not int
                or code not in (0, 1)
                or (code == 1) != any(outcome in ("error", "failure") for _, outcome, _ in cases)
            ):
                raise ValueError("pytest_exit_and_junit_disagree")
            builds.append(
                build_record(
                    kind,
                    repo,
                    identity,
                    commit,
                    start,
                    observed,
                    code,
                    identity,
                    path.name,
                )
            )
        else:
            build = builds_by_identity.get(("github_actions", repo, identity))
            if (
                not build
                or build["sha"] != commit
                or utc(build["prediction_at"]) != start
                or observed < utc(build["available_at"])
            ):
                raise ValueError(
                    "JUnit evidence does not match the verified GitHub Actions attempt"
                )
        if start >= observed:
            raise ValueError("invalid_experiment_order")
        runs.append((kind, repo, identity, commit, start, observed, candidates, cases, path.name))
    return builds, runs


def recommendation_rows(runs, dropped):
    result = []
    histories = defaultdict(list)
    for kind, repo, run, commit, prediction, available, candidates, cases, path in sorted(
        runs, key=lambda run: (run[4], run[2])
    ):
        per_test = Counter(item[0] for item in cases)
        for test, outcome, duration in cases:
            if per_test[test] > 1:
                dropped["tests:duplicate_or_ambiguous_execution"] += 1
                continue
            prior = [
                (time, status, elapsed)
                for time, status, elapsed in histories[kind, repo, test]
                if time < prediction
            ]
            if test not in candidates and not prior:
                dropped["tests:no_pre_prediction_candidate_evidence"] += 1
                continue
            latest = max((item[0] for item in prior), default=None)
            durations = [item[2] for item in prior if item[2] is not None]
            denominator = sum(item[1] != "skipped" for item in prior)
            failures = sum(item[1] in ("error", "failure") for item in prior)
            result.append(
                {
                    "id": f"{kind}/{repo}/{run}/{test}",
                    "source": kind,
                    "source_record": run,
                    "repository": repo,
                    "sha": commit,
                    "prediction_at": iso(prediction),
                    "available_at": iso(available),
                    "test_id": test,
                    "target": outcome,
                    "duration_ms": duration,
                    "feature_observed_at": iso(latest) if latest else None,
                    "features": {
                        "prior_test_executions": len(prior),
                        "prior_test_failure_rate": round(failures / denominator, 8)
                        if denominator
                        else None,
                        "prior_mean_duration_ms": round(sum(durations) / len(durations), 8)
                        if durations
                        else None,
                    },
                    "provenance": {"input": path, "locator": test},
                }
            )
        for test, outcome, duration in cases:
            if per_test[test] == 1:
                histories[kind, repo, test].append((available, outcome, duration))
    return result
