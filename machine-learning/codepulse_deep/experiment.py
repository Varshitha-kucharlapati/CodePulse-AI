import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter_ns

import numpy as np
from sklearn.metrics import average_precision_score
from sklearn.model_selection import ParameterGrid
from threadpoolctl import threadpool_limits

from backend.features import fit_preprocessor, transform
from backend.prediction.evaluation import metrics
from backend.prediction.runtime import calibrated, digest, raw_scores, versions
from backend.prediction.training import (
    IDENTITY,
    PLANS,
    estimator,
    fit_calibration,
    matrix,
    plan_rows,
    prepare,
    threshold_for,
    validation_stages,
)
from codepulse_deep.compute import measure
from codepulse_deep.embedding import MODEL, REVISION, TOKENS, Encoder
from codepulse_deep.fusion import Fusion
from codepulse_deep.source import extract, rank

FAMILIES = ("logistic", "xgboost")
STAGES = ("train", "tune", "calibrate", "select", "test")


def sample(rows, limit):
    return sorted(rows, key=lambda row: (rank(row["id"]), row["id"]))[:limit]


def paired_inputs(partitions, repositories, config, fractions):
    requests = set()
    plans = {}
    for plan, (folds, _) in partitions.items():
        full = {
            "train": folds["train"],
            "test": folds["test"],
            **validation_stages(folds["validation"], fractions),
        }
        attempted = {
            stage: sample(full[stage], config["rows_per_stage"][stage]) for stage in STAGES
        }
        plans[plan] = (full, attempted)
        requests.update(
            (row["repository"], row["sha"]) for rows in attempted.values() for row in rows
        )
    with ThreadPoolExecutor(max_workers=4) as workers:
        keys = sorted(requests)
        inputs = dict(
            zip(
                keys,
                workers.map(lambda key: extract(repositories / key[0], key[1]), keys),
                strict=True,
            )
        )
    return plans, inputs


def matched(attempted, extracted):
    rows, coverage = {}, {}
    for stage, choices in attempted.items():
        usable = []
        skipped = Counter()
        for row in choices:
            text, reason = extracted[row["repository"], row["sha"]]
            if reason:
                skipped[reason] += 1
            else:
                usable.append(row)
        rows[stage] = usable
        coverage[stage] = {
            "attempted": len(choices),
            "matched": len(usable),
            "excluded": dict(skipped),
            "unique_commits": len({row["sha"] for row in usable}),
            "identity_sha256": rank(json.dumps(sorted(row["id"] for row in usable))),
        }
    return rows, coverage


def fit_structured(stages, features):
    training = [features[row["id"]] for row in stages["train"]]
    fitted = fit_preprocessor(training, {row["id"]: "train" for row in training})
    return fitted, {
        name: matrix(rows, features, fitted)
        for name, rows in stages.items()
        if rows and name != "test"
    }


def calibrator(candidate, raw, labels):
    if len(set(labels)) < 2:
        candidate["calibration_fit"] = "unavailable_single_class_or_empty"
        return IDENTITY
    candidate["calibration_fit"] = "sigmoid"
    return fit_calibration(raw, labels)


def finish(candidate, scores, targets):
    probabilities = [calibrated(value, candidate["calibration"]) for value in scores]
    candidate["threshold"] = float(threshold_for(targets, probabilities))
    candidate["validation"] = metrics(targets, probabilities, candidate["threshold"])


def fit_baseline(family, data, configuration):
    train, tune = data["train"], data["tune"]
    count = int(train[1].sum())
    prior = count / len(train[1])
    best = None
    grid = []
    for params in ParameterGrid(configuration["grids"][family]):
        fitted = estimator(family, params, configuration["seed"], count, len(train[1]) - count).fit(
            train[0], train[1]
        )
        ranking = raw_scores(family, fitted, prior, tune[0], tune[2])
        ap = float(average_precision_score(tune[1], ranking))
        grid.append({"parameters": params, "tuning_ap": ap})
        if best is None or ap > best["tuning_ap"]:
            best = {"family": family, "parameters": params, "tuning_ap": ap, "model": fitted}
    best["grid"] = grid
    best["calibration"] = IDENTITY
    if "calibrate" in data:
        x, y, rows = data["calibrate"]
        best["calibration"] = calibrator(best, raw_scores(family, best["model"], prior, x, rows), y)
    else:
        best["calibration_fit"] = "unavailable_single_class_or_empty"
    x, y, rows = data["select"]
    finish(best, raw_scores(family, best["model"], prior, x, rows), y)
    return best


def fit_fusion(data, representations, config, device):
    train, tune = data["train"], data["tune"]
    best = None
    grid = []
    for width in config["head_widths"]:
        head = Fusion(device, config["seed"], width).fit(
            train[0], representations["train"], train[1]
        )
        ap = float(average_precision_score(tune[1], head.predict(tune[0], representations["tune"])))
        grid.append({"width": width, "tuning_ap": ap})
        if best is None or ap > best["tuning_ap"]:
            best = {
                "family": "fusion",
                "parameters": {"width": width},
                "tuning_ap": ap,
                "model": head,
            }
    best["grid"] = grid
    best["calibration"] = IDENTITY
    if "calibrate" in data:
        x, y, _ = data["calibrate"]
        best["calibration"] = calibrator(
            best, best["model"].predict(x, representations["calibrate"]), y
        )
    else:
        best["calibration_fit"] = "unavailable_single_class_or_empty"
    x, y, _ = data["select"]
    finish(best, best["model"].predict(x, representations["select"]), y)
    return best


def align(rows, extracted, cache):
    return {
        stage: np.asarray(
            [cache[rank(extracted[row["repository"], row["sha"]][0])] for row in pool]
        )
        for stage, pool in rows.items()
        if pool
    }


def see_test(candidate, data, latency, peak, raw):
    probabilities = [calibrated(value, candidate["calibration"]) for value in raw]
    return {key: value for key, value in candidate.items() if key != "model"} | {
        "test": metrics(data[1], probabilities, candidate["threshold"]),
        "inference_latency": latency,
        "inference_memory": peak,
    }


def infer_cost(candidate, preprocessor, rows, *, encoder=None, texts=()):
    def predict(index):
        features = rows[index]
        values = [transform(features, preprocessor)["values"]]
        if encoder is None:
            raw = raw_scores(candidate["family"], candidate["model"], 0, values, [features])[0]
        else:
            raw = candidate["model"].predict(values, encoder.encode([texts[index]]))[0]
        return calibrated(raw, candidate["calibration"])

    predict(0)
    samples = []
    with measure() as resources:
        for index in range(min(24, len(rows))):
            start = perf_counter_ns()
            predict(index)
            samples.append((perf_counter_ns() - start) / 1_000_000)
    return {
        "p50_ms": float(np.percentile(samples, 50)),
        "p95_ms": float(np.percentile(samples, 95)),
        "observations": len(samples),
    }, resources


def benefit(plans, resources, config):
    criteria = config["benefit"]
    details = {}
    for plan, block in plans.items():
        if "matched_comparison" not in block:
            details[plan] = {"eligible": False, "reason": block["status"]}
            continue
        models = block["matched_comparison"]
        simple = [models[name] for name in FAMILIES] + list(
            block["existing_full_fit_on_same_test"].values()
        )
        fusion = models["fusion"]
        ap = [item["test"]["pr_auc_ap"] for item in simple]
        if fusion["test"]["pr_auc_ap"] is None or any(value is None for value in ap):
            details[plan] = {"eligible": False, "reason": "test_failure_support_unavailable"}
            continue
        comparisons = {
            "average_precision_gain": fusion["test"]["pr_auc_ap"] - max(ap),
            "brier_delta": fusion["test"]["brier"] - min(item["test"]["brier"] for item in simple),
            "p95_ratio_to_fastest_baseline": fusion["inference_latency"]["p95_ms"]
            / min(item["inference_latency"]["p95_ms"] for item in simple),
            "encoder_load_rss_increase_mib": resources["encoder_load"]["rss_increase_mib"],
        }
        details[plan] = comparisons | {
            "eligible": comparisons["average_precision_gain"] >= criteria["ap_gain"]
            and comparisons["brier_delta"] <= criteria["brier_margin"]
            and comparisons["p95_ratio_to_fastest_baseline"] <= criteria["p95_ratio"]
            and comparisons["encoder_load_rss_increase_mib"] <= criteria["rss_overhead_mib"],
        }
    return {
        "meets_all_prespecified_benefit_criteria": all(row["eligible"] for row in details.values()),
        "plans": details,
        "criteria": criteria,
    }


def run(args, config, baseline):
    from importlib.metadata import version

    records, features = prepare(args.dataset)
    folds = {plan: plan_rows(args.dataset, plan, records, features) for plan in PLANS}
    resources = {}
    with measure() as resources["git_collection"]:
        plans, extracted = paired_inputs(
            folds, args.repositories, config, baseline["validation_fractions"]
        )
    experiments, results = {}, {}
    with threadpool_limits(limits=1):
        for plan, (full, attempted) in plans.items():
            pairs, coverage = matched(attempted, extracted)
            block = results[plan] = {"coverage": coverage}
            if not pairs["test"] or any(
                len({row["target"] for row in pairs[stage]}) < 2
                for stage in ("train", "tune", "select")
            ):
                block["status"] = "insufficient_matched_support"
                continue
            fitted, data = fit_structured(pairs, features)
            originals_fitted, originals = fit_structured(full, features)
            matched_heads, existing_heads = {}, {}
            for family in FAMILIES:
                with measure() as cost:
                    head = fit_baseline(family, data, baseline)
                head["fit_resources"] = cost
                matched_heads[family] = head
                with measure() as cost:
                    original = fit_baseline(family, originals, baseline)
                original["fit_resources"] = cost
                existing_heads[family] = original
            experiments[plan] = (
                pairs,
                fitted,
                data,
                originals_fitted,
                matched_heads,
                existing_heads,
            )
        if not experiments:
            raise ValueError("No plan has enough matched, verified source and labels")
        with measure() as resources["encoder_load"]:
            encoder = Encoder(args.checkpoint, args.device, args.weights_manifest)
        unique = {}
        for text, reason in extracted.values():
            if not reason:
                unique.setdefault(rank(text), text)
        cache = {}
        with measure() as resources["embedding_extraction"]:
            keys = sorted(unique)
            for index in range(0, len(keys), 8):
                batch = keys[index : index + 8]
                cache.update(
                    zip(batch, encoder.encode([unique[key] for key in batch]), strict=True)
                )
        resources["encoder"] = {
            "parameter_count": encoder.parameter_count,
            "checkpoint_bytes": encoder.checkpoint_bytes,
            "unique_patches": len(cache),
            "tokens": encoder.token_count,
            "max_tokens_per_patch": TOKENS,
        }
        frozen = {}
        for plan, (pairs, _, data, _, _, _) in experiments.items():
            representations = align(pairs, extracted, cache)
            with measure() as cost:
                fusion = fit_fusion(data, representations, config, encoder.device)
            fusion["fit_resources"] = cost
            frozen[plan] = (fusion, representations)
        # Every model, preprocessing operation and threshold is frozen before held-out evaluation.
        for plan, (
            pairs,
            fitted,
            _,
            originals_fitted,
            matched_heads,
            existing_heads,
        ) in experiments.items():
            fusion, representations = frozen[plan]
            test_data = matrix(pairs["test"], features, fitted)
            x, _, feature_rows = test_data
            texts = [extracted[row["repository"], row["sha"]][0] for row in pairs["test"]]
            block = results[plan]
            block["status"] = "measured"
            block["matched_comparison"] = {}
            block["existing_full_fit_on_same_test"] = {}
            for name, head in matched_heads.items():
                timing, memory = infer_cost(head, fitted, feature_rows)
                raw = raw_scores(name, head["model"], 0, x, feature_rows)
                block["matched_comparison"][name] = see_test(head, test_data, timing, memory, raw)
            timing, memory = infer_cost(fusion, fitted, feature_rows, encoder=encoder, texts=texts)
            block["matched_comparison"]["fusion"] = see_test(
                fusion,
                test_data,
                timing,
                memory,
                fusion["model"].predict(x, representations["test"]),
            )
            original_test = matrix(pairs["test"], features, originals_fitted)
            for name, head in existing_heads.items():
                timing, memory = infer_cost(head, originals_fitted, feature_rows)
                raw = raw_scores(name, head["model"], 0, original_test[0], feature_rows)
                block["existing_full_fit_on_same_test"][name] = see_test(
                    head, original_test, timing, memory, raw
                )
    if args.device == "cuda":
        resources["gpu_peak_allocated_bytes"] = encoder.torch.cuda.max_memory_allocated()
    return {
        "model": MODEL,
        "revision": REVISION,
        "device": args.device,
        "configuration": config,
        "dataset_manifest_sha256": digest(args.dataset / "manifest.json"),
        "versions": versions()
        | {name: version(name) for name in ("torch", "transformers", "psutil")},
        "resources": resources,
        "plans": results,
        "integration_decision": benefit(results, resources, config),
    }
