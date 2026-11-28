def number(value):
    return "—" if value is None else f"{value:.4f}"


def markdown(result):
    model = result["deployment"]
    lines = [
        "# CI build failure model evaluation",
        "",
        f"Deployable model **{model['family']}** (`{model['model_version']}`).",
        "Selection, calibration, and thresholds were frozen before held-out scoring.",
        "",
        "The task covers completed GitHub Actions attempts with verified success or failure. "
        "Metrics apply to rows with at least one eligible prior outcome.",
        "PR-AUC is average precision. ECE uses eight equal-width bins. Latency is measured "
        "single-row preprocessing and prediction on the training host in milliseconds.",
        "",
    ]
    for plan, data in result["plans"].items():
        lines += [
            f"## {plan.replace('_', ' ').title()}",
            "",
            f"Validation selected **{data['selected']}**.",
            "",
            "| Fold | Eligible | Abstained | Repositories |",
            "| --- | ---: | ---: | --- |",
        ]
        for fold, coverage in data["coverage"].items():
            repositories = ", ".join(data["repositories"][fold])
            lines.append(
                f"| {fold} | {coverage['eligible']} | {coverage['abstained']} | {repositories} |"
            )
        lines += [
            "",
            "| Validation stage | Rows | Failures |",
            "| --- | ---: | ---: |",
        ]
        for stage, values in data["validation_stages"].items():
            lines.append(f"| {stage} | {values['rows']} | {values['positives']} |")
        lines += [
            "",
            "| Candidate | Validation AP | Validation Brier | Precision | Recall | F1 | PR-AUC "
            "| ROC-AUC | Brier | ECE | TN / FP / FN / TP | p50 / p95 ms |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for name, row in data["models"].items():
            value = row["test"]
            scores = [row["validation"]["pr_auc_ap"], row["validation"]["brier"]]
            scores.extend(
                value[key]
                for key in ("precision", "recall", "f1", "pr_auc_ap", "roc_auc", "brier", "ece")
            )
            cells = " | ".join(number(score) for score in scores)
            cells += " | " + " / ".join(
                str(count) for row in value["confusion_matrix"] for count in row
            )
            speed = row["test_latency"]
            lines.append(f"| {name} | {cells} | {speed['p50_ms']:.3f} / {speed['p95_ms']:.3f} |")
        lines += [
            "",
            "### Test calibration for the selected model",
            "",
            "| Bin | Cases | Mean probability | Observed failure rate |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for bucket in data["models"][data["selected"]]["test"]["calibration"]:
            lines.append(
                f"| {bucket['bin']} | {bucket['count']} | "
                f"{bucket['mean_probability']:.4f} | {bucket['observed_rate']:.4f} |"
            )
        lines.append("")
    deployment = result["plans"]["cross_repository"]["models"][model["family"]]["test"]
    if deployment["recall"] == 0 and deployment["positives"]:
        lines += [
            "The deployable model detected zero held-out failures at its frozen threshold. "
            "It is an experimental score and is unsuitable as a CI gate.",
            "",
        ]
    lines += [
        "The cross-repository evaluation is warm-start. Its fitted repositories are disjoint. "
        "At each prediction, past outcomes already observed in that repository may be inputs.",
        "",
        "The companion JSON contains the full hyperparameter search, thresholds, all calibration "
        "bins, and metric values for every candidate.",
        "",
    ]
    return "\n".join(lines)
