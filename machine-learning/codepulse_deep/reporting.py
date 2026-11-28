def fmt(value):
    return "—" if value is None else f"{value:.4f}"


def markdown(report):
    decision = report["integration_decision"]
    accepted = decision["meets_all_prespecified_benefit_criteria"]
    lines = [
        "# Frozen code embeddings experiment",
        "",
        f"Encoder `{report['model']}` at revision `{report['revision']}`.",
        f"Execution device **{report['device']}**.",
        "The experiment met the prespecified benefit criteria."
        if accepted
        else "**Retain the existing structured model.** The embedding model did not meet "
        "the prespecified benefit criteria.",
        "",
        "The reference commit and repository split assignments remain unchanged. Within each "
        "stage the experiment takes a fixed hash-ordered sample and retains only cases with local, "
        "eligible text diffs. All compared models are scored on the exact same retained test rows.",
        "Matched baselines are refitted on the matched training cohort. Existing full-fit "
        "baselines "
        "are reproduced using their original training and validation folds.",
        "",
    ]
    for plan, result in report["plans"].items():
        lines += [
            f"## {plan.replace('_', ' ').title()}",
            "",
            "| Stage | Attempted | Matched | Unique commits |",
            "| --- | ---: | ---: | ---: |",
        ]
        for stage, counts in result["coverage"].items():
            lines.append(
                f"| {stage} | {counts['attempted']} | {counts['matched']} | "
                f"{counts['unique_commits']} |"
            )
        if result["status"] != "measured":
            lines += [
                "",
                "Metrics unavailable because the matched stages lacked required support.",
                "",
            ]
            continue
        lines += [
            "",
            "| Comparison | Precision | Recall | F1 | PR-AUC | ROC-AUC | Brier | ECE | p50 / "
            "p95 ms |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        for cohort, label in (
            ("matched_comparison", "matched"),
            ("existing_full_fit_on_same_test", "full-fit"),
        ):
            for name, model in result[cohort].items():
                test = model["test"]
                scores = " | ".join(
                    fmt(test[key])
                    for key in ("precision", "recall", "f1", "pr_auc_ap", "roc_auc", "brier", "ece")
                )
                time = model["inference_latency"]
                lines.append(
                    f"| {label} {name} | {scores} | {time['p50_ms']:.3f} / {time['p95_ms']:.3f} |"
                )
        lines += [
            "",
            f"Matched test support is {test['rows']} attempts with {test['positives']} failures.",
            "",
        ]
        fusion = result["matched_comparison"]["fusion"]
        if fusion["calibration_fit"] != "sigmoid":
            lines += [
                "The matched calibration slice lacked both classes. Matched candidates "
                "used their raw probability scores.",
                "",
            ]
        elif fusion["calibration"].get("slope") == 0:
            lines += [
                "Fusion's frozen calibration mapped its scores to a constant probability.",
                "",
            ]
    resource = report["resources"]
    lines += [
        "## Compute and memory",
        "",
        "| Phase | Wall seconds | Process CPU seconds | Peak RSS MiB | RSS increase MiB |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name in ("git_collection", "encoder_load", "embedding_extraction"):
        data = resource[name]
        lines.append(
            f"| {name} | {data['wall_seconds']:.3f} | {data['cpu_seconds']:.3f} | "
            f"{data['rss_peak_mib']:.1f} | {data['rss_increase_mib']:.1f} |"
        )
    encoder = resource["encoder"]
    lines += [
        "",
        f"The frozen encoder processed {encoder['tokens']} tokens across "
        f"{encoder['unique_patches']} distinct diffs and has "
        f"{encoder['parameter_count']} parameters.",
        "Warmed inference times include structured preprocessing and, for fusion, tokenization "
        "and fresh encoding. They exclude Git reads and model startup.",
        "RSS is sampled for the whole experiment process. Encoder load overhead is measured "
        "after the structured baselines fit. Parent CPU time excludes Git child processes.",
        "",
        "The companion JSON contains calibration bins, confusion matrices, model fit "
        "resource usage, exclusion reasons, and the decision criteria.",
        "",
    ]
    return "\n".join(lines)
