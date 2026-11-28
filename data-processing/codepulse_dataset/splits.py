from collections import defaultdict

from codepulse_dataset.io import utc


def groups(rows):
    parents = {}

    def root(value):
        parents.setdefault(value, value)
        while parents[value] != value:
            parents[value] = parents[parents[value]]
            value = parents[value]
        return value

    for row in rows:
        if "paired_sha" in row:
            left, right = sorted((root(row["sha"]), root(row["paired_sha"])))
            parents[right] = left
    return {row["id"]: root(row["sha"]) for row in rows}


def assign(rows, spec, cross_repository):
    train_end, val_end = utc(spec["train_end"]), utc(spec["validation_end"])
    val_repos, test_repos = set(spec["validation_repositories"]), set(spec["test_repositories"])
    if train_end >= val_end or val_repos & test_repos:
        raise ValueError("Invalid split configuration")
    identities = groups(rows)
    per_group = defaultdict(list)
    for row in rows:
        time, known = utc(row["prediction_at"]), utc(row["available_at"])
        phase = "train" if time < train_end else "validation" if time < val_end else "test"
        role = (
            "test"
            if row["repository"] in test_repos
            else "validation"
            if row["repository"] in val_repos
            else "train"
        )
        reason = None
        if cross_repository and phase != role:
            reason = "outside_repository_time_window"
        elif (phase == "train" and known >= train_end) or (
            phase == "validation" and known >= val_end
        ):
            reason = "label_not_mature_at_cutoff"
        per_group[identities[row["id"]]].append((row, phase, reason))
    result = []
    for identity, members in per_group.items():
        phases = {phase for _, phase, _ in members}
        mixed = len(phases) > 1
        invalid = any(reason for _, _, reason in members)
        for row, phase, reason in members:
            if mixed or invalid:
                phase, reason = (
                    "excluded",
                    "group_crosses_time_boundary" if mixed else reason or "group_member_excluded",
                )
            result.append({"id": row["id"], "group_sha": identity, "fold": phase, "reason": reason})
    assignments = sorted(result, key=lambda row: row["id"])
    verify(rows, assignments, train_end, val_end, cross_repository)
    return assignments


def verify(rows, assignments, train_end, val_end, cross):
    index = {row["id"]: row for row in rows}
    if len(assignments) != len(index) or len({item["id"] for item in assignments}) != len(index):
        raise ValueError("Non-unique split assignments")
    seen_groups, seen_repos = {}, {}
    for item in assignments:
        row, fold = index[item["id"]], item["fold"]
        if fold == "excluded":
            continue
        time, label = utc(row["prediction_at"]), utc(row["available_at"])
        correct = {
            "train": time < train_end and label < train_end,
            "validation": train_end <= time < val_end and label < val_end,
            "test": time >= val_end,
        }
        if not correct[fold] or seen_groups.setdefault(item["group_sha"], fold) != fold:
            raise ValueError("Temporal or identity leakage across splits")
        if cross and seen_repos.setdefault(row["repository"], fold) != fold:
            raise ValueError("Repository leakage")
