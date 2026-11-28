from collections import Counter
from statistics import median

from codepulse_dataset.io import utc


def counts(rows):
    return dict(Counter(str(row["target"]) for row in rows))


def analysis(tasks, splits, dropped, catalog):
    result = {
        "exclusions_and_deduplication": dict(sorted(dropped.items())),
        "benchmark_catalog_pairs": len(catalog),
        "benchmark_usable_pairs": sum(row["usable"] for row in catalog),
        "tasks": {},
    }
    for task, rows in tasks.items():
        cohorts = {}
        for source in sorted({row["source"] for row in rows}):
            subset = [row for row in rows if row["source"] == source]
            times = sorted((row["prediction_at"] for row in subset), key=utc)
            cohorts[source] = {
                "rows": len(subset),
                "labels": counts(subset),
                "repositories": sorted({row["repository"] for row in subset}),
                "min_prediction_at": times[0],
                "max_prediction_at": times[-1],
                "rows_by_quarter": dict(
                    Counter(
                        f"{value.year}-Q{(value.month - 1) // 3 + 1}"
                        for value in (utc(row["prediction_at"]) for row in subset)
                    )
                ),
            }
        lookup = {row["id"]: row for row in rows}
        partition_summary = {}
        for name, assignments in splits[task].items():
            partition_summary[name] = {}
            for fold in ("train", "validation", "test", "excluded"):
                selected = [lookup[item["id"]] for item in assignments if item["fold"] == fold]
                partition_summary[name][fold] = {
                    "rows": len(selected),
                    "labels": counts(selected),
                    "repositories": len({row["repository"] for row in selected}),
                    "exclusions": dict(
                        Counter(
                            item["reason"]
                            for item in assignments
                            if item["fold"] == fold and item["reason"]
                        )
                    ),
                }
        positive = (
            sum(row["target"] == 1 for row in rows)
            if task != "test"
            else sum(row["target"] in ("failure", "error") for row in rows)
        )
        result["tasks"][task] = {
            "rows": len(rows),
            "labels": counts(rows),
            "positive_fraction": positive / len(rows) if rows else None,
            "cohorts": cohorts,
            "splits": partition_summary,
            "missing_features": {
                feature: sum(row["features"][feature] is None for row in rows)
                for feature in rows[0]["features"]
            }
            if rows
            else {},
        }
        if task == "test":
            durations = [row["duration_ms"] for row in rows if row["duration_ms"] is not None]
            result["tasks"][task]["durations_ms"] = {
                "missing": len(rows) - len(durations),
                "min": min(durations) if durations else None,
                "median": median(durations) if durations else None,
                "max": max(durations) if durations else None,
            }
    return result


def markdown(report):
    lines = [
        "# CodePulse AI dataset exploratory analysis",
        "",
        "This report is generated from the reproducible reference inputs. Counts describe the "
        "selected cohorts.",
        "",
        "| Task | Rows | Observed labels | Positive fraction |",
        "| --- | ---: | --- | ---: |",
    ]
    for task, block in report["tasks"].items():
        fraction = block["positive_fraction"]
        percentage = f"{fraction:.1%}" if fraction is not None else "Unavailable"
        labels = ", ".join(f"{key}={value}" for key, value in sorted(block["labels"].items()))
        lines.append(f"| {task} | {block['rows']} | {labels} | {percentage} |")
    lines += [
        "",
        "## Coverage",
        "",
        f"The benchmark catalog contains {report['benchmark_catalog_pairs']} structurally "
        "valid pairs. "
        f"Of these, {report['benchmark_usable_pairs']} have date-verified, ordered versions in "
        "this release.",
        "",
        "| Task | Source | Rows | Repositories | First prediction (UTC) | Last prediction (UTC) |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for task, block in report["tasks"].items():
        for source, cohort in block["cohorts"].items():
            lines.append(
                f"| {task} | {source} | {cohort['rows']} | {len(cohort['repositories'])} | "
                f"{cohort['min_prediction_at'][:10]} | {cohort['max_prediction_at'][:10]} |"
            )
    lines += [
        "",
        "## Split sizes",
        "",
        "| Task | Evaluation | Train | Validation | Test | Excluded |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for task, block in report["tasks"].items():
        for plan, values in block["splits"].items():
            cells = " | ".join(
                str(values[key]["rows"]) for key in ("train", "validation", "test", "excluded")
            )
            lines.append(f"| {task} | {plan} | {cells} |")
    lines += ["", "## Missing values and imbalance", ""]
    for task, block in report["tasks"].items():
        missing = ", ".join(
            f"`{key}` {value}" for key, value in sorted(block["missing_features"].items())
        )
        lines.append(f"- **{task}** null feature counts are {missing or 'unavailable'}.")
    test = report["tasks"]["test"]
    stats = test["durations_ms"]
    lines += [
        f"- The available current-test duration targets have median {stats['median']} ms "
        f"and range {stats['min']}–{stats['max']} ms. Missing durations: {stats['missing']}.",
        "- The defect class balance is imposed by the benchmark's paired design. It cannot "
        "estimate defect prevalence.",
        "- The controlled test runs are a coverage check. Their small sample, shared commit, "
        "and observed outcomes do not support comparative ranking evaluation.",
        "",
        "## Data quality decisions",
        "",
        "| Reason | Count |",
        "| --- | ---: |",
    ]
    lines.extend(
        f"| `{key}` | {value} |" for key, value in report["exclusions_and_deduplication"].items()
    )
    lines += [
        "",
        "The companion `analysis.json` contains cohort quarter counts, class distributions by "
        "fold, and split exclusion reasons.",
        "",
    ]
    return "\n".join(lines)
