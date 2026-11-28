import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ML = ROOT / "machine-learning"


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate frozen code embeddings for CI prediction"
    )
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--repositories", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data-processing/reference")
    parser.add_argument("--config", type=Path, default=ML / "deep-experiment.json")
    parser.add_argument("--weights-manifest", type=Path, default=ML / "codeberta-checkpoint.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.device == "cuda":
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    from codepulse_deep.experiment import run
    from codepulse_deep.reporting import markdown

    config = json.loads(args.config.read_text(encoding="utf-8"))
    baseline = json.loads((ML / "ci-training.json").read_text(encoding="utf-8"))
    report = run(args, config, baseline)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "deep-evaluation.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (args.output / "deep-evaluation.md").write_text(
        markdown(report), encoding="utf-8", newline="\n"
    )
    print(
        "Benefit gate passed:",
        report["integration_decision"]["meets_all_prespecified_benefit_criteria"],
    )


if __name__ == "__main__":
    main()
