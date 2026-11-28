"""Validate the probability bands against the locked unseen-repository CI fold."""

import argparse
import json
from pathlib import Path
from statistics import fmean

from backend.prediction.runtime import DEFAULT_PATH, digest, load_model
from backend.prediction.training import plan_rows, prepare, write_json
from backend.release.engine import POLICY_VERSION, Policy


def evaluate(dataset, model, policy):
    records, features = prepare(dataset)
    folds, _ = plan_rows(dataset, "cross_repository", records, features)
    bands = {"low": [], "moderate": [], "high": []}
    for row in folds["test"]:
        score = model.predict(features[row["id"]])["failure_probability"]
        label = (
            "high"
            if score >= policy.high_probability
            else "moderate"
            if score >= policy.low_probability
            else "low"
        )
        bands[label].append((score, row["target"]))
    rates = [
        fmean(t for _, t in bands[band]) for band in ("low", "moderate", "high") if bands[band]
    ]
    return {
        "ordered_observed_failure_rates": len(rates) == 3 and rates[0] < rates[1] < rates[2],
        "policy_version": POLICY_VERSION,
        "model_version": model.metadata["model_version"],
        "model_artifact_checksums": model.metadata["sha256"],
        "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "scope": "probability_bands_only_on_unseen_repository_ci_builds",
        "repositories": sorted({row["repository"] for row in folds["test"]}),
        "policy": policy.model_dump(),
        "bands": {
            band: {
                "builds": len(examples),
                "failures": sum(target for _, target in examples),
                "observed_failure_rate": fmean(t for _, t in examples) if examples else None,
                "mean_probability": fmean(p for p, _ in examples) if examples else None,
            }
            for band, examples in bands.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("data-processing/reference"))
    parser.add_argument("--artifact", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    policy = Policy.model_validate(json.loads(args.policy.read_text())) if args.policy else Policy()
    config = json.loads((args.artifact / "training-config.json").read_text(encoding="utf-8"))
    if config["dataset_manifest_sha256"] != digest(args.dataset / "manifest.json"):
        parser.error("Dataset must match the locked split used for this model")
    model = load_model(args.artifact)
    write_json(args.output, evaluate(args.dataset, model, policy))


if __name__ == "__main__":
    main()
