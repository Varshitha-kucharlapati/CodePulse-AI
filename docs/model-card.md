# CI build failure model card

| Item                 | Bundled release                                                       |
| -------------------- | --------------------------------------------------------------------- |
| Artifact             | `ci-ce0be6ea86fa874b`, calibrated XGBoost                             |
| Feature contract     | `codepulse-features/1.0`                                              |
| Validation selection | Repository-disjoint validation, 35 selection attempts                 |
| Target               | Failure versus success of a completed GitHub Actions workflow attempt |
| Minimum evidence     | One eligible outcome known in the previous 30 days for the repository |
| Intended audience    | Developers and reviewers inspecting CI evidence                       |

## Use

Treat the probability as experimental advisory evidence. The predictor serves eligible commit SHAs and declines when required history or a compatible model is unavailable. Keep standard CI and human review in place. This score has no validated deployment gating, defect prediction or per-test failure use. There is no validated per-prediction uncertainty interval.

## Training and validation

Only the GitHub Actions cohort in the checksum-verified reference release contributes fitting rows. Inputs are the prior verified outcome count and failure rate over 30 days. The feature builder excludes all attempts of the current SHA and anything unavailable before prediction. Completed success and failure outcomes supply the label. A pipeline fitted on training data handles preprocessing and weighting. Chronological validation stages separate hyperparameter tuning, sigmoid probability calibration and selection with a frozen F1 threshold.

The cross-repository fit used 710 eligible attempts from `actions/cache` and `actions/setup-python`. The validation repository was `actions/setup-node`. The held-out test was `pallets/flask`. Known earlier outcomes from the held-out repository can warm its features at evaluation time. The chronological study independently selected a decision tree.

## Held-out evidence

| Selection plan             | Scored | Failures | PR-AUC | ROC-AUC |  Brier | Precision / recall / F1  | TN / FP / FN / TP |
| -------------------------- | -----: | -------: | -----: | ------: | -----: | ------------------------ | ----------------- |
| Future, decision tree      |    354 |       51 | 0.1399 |  0.4628 | 0.1346 | 0.1441 / 1.0000 / 0.2519 | 0 / 303 / 0 / 51  |
| Unseen repository, XGBoost |     80 |       10 | 0.1188 |  0.4114 | 0.1180 | 0 / 0 / 0                | 64 / 6 / 10 / 0   |

Future evaluation abstained on 39 attempts. In the unseen-repository sample, 71 scores in the lowest populated calibration bin averaged 4.62% against 14.08% observed failures. The second populated bin averaged 13.92% against zero failures across nine attempts. The historical rate baseline reached 0.1882 average precision and 0.1096 Brier for that cohort. Warmed p95 inference was 0.629 ms for XGBoost, including transformation and scoring on the reference host. [Measured calibration, cohort details and baselines](../machine-learning/ci-evaluation.md)

## Explanations, risks, and monitoring

Native TreeSHAP contributions reconstruct raw log-odds. The service applies the same binary link and fitted calibrator used in inference, verifies the displayed probability, and labels the attribution units. Interpret the features as associations. Few repositories, one unseen test repository, correlated workflow attempts and low failure counts limit transfer and calibration claims.

Promotion requires sufficient held-out support, improvement over the prevalence references, measurable recall and explicit approval. The bundled artifact fails those gates. In production monitoring, labeled performance joins eligible forecasts with later matching verified outcomes. Reports separate unmatched prediction counts, inference latency, distribution and drift diagnostics. [Explainability](ci-explainability.md) · [Promotion and monitoring](mlops.md)

## Reproduce

Install `testing/requirements.txt` in a Python 3.12 environment. From the repository root, run the following command on one line to keep checked-in reports intact.

```sh
python -m backend.prediction.training --artifact .dataset-work/model-card/model --report .dataset-work/model-card/report
```

The trainer verifies reference data hashes before fitting. Compare the artifact's metadata, schema fingerprint and holdout metrics against the [published report JSON](../machine-learning/ci-evaluation.json). Latency depends on the evaluation host. See the [dataset pipeline](../data-processing/README.md) if rebuilding the input snapshots.

On 28 November 2026, a local reproduction matched the model version, artifact checksums and non-latency metrics on both evaluation plans.
