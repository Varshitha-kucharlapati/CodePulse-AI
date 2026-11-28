# CI build failure prediction

CodePulse ships a fitted model for predicting whether a GitHub Actions build attempt will end in failure. The API returns a score from the saved model when evidence meets the requirements below. The shipped score is experimental. The unseen-repository test caught no failures at the frozen decision threshold, which rules out using this release as a CI gate.

## Reproduce the experiment

Install the pinned Python dependencies from `testing/requirements.txt`, then run from the repository root:

```sh
python -m backend.prediction.training
```

The command verifies the reference dataset hashes, trains the candidates, and writes the selected estimator, preprocessing artifact, feature schema, training configuration, and model metadata under `backend/prediction/artifacts/`. It also writes the measured reports in `machine-learning/`. To reproduce without overwriting the published release, pass separate `--artifact` and `--report` directories. The seed, grids, validation partitions, and selection tolerances are in `machine-learning/ci-training.json`.

The primary cohort is the reference dataset's GitHub Actions attempts with verified success or failure. This release does not use TravisTorrent, controlled local builds, or defect labels for fitting. It uses only the number of verified prior outcomes and the prior failure rate available within 30 days. The shared feature schema retains nulls for other unavailable inputs. A case requires at least one eligible prior outcome for training, evaluation, and production scoring.

The chronological and cross-repository experiments start from the independently prepared dataset splits. Each validation fold is divided chronologically into tuning, calibration, and selection stages. Shared commit groups that cross stage boundaries are dropped, and outcomes that were unavailable before the next stage are excluded. Preprocessing is fitted only on training rows. The learned candidates use balanced class weights, or a training class ratio for XGBoost. Majority uses training prevalence with a 0.5 threshold. The historical baseline uses the trailing empirical failure rate. Learned candidates use an unweighted sigmoid fitted separately on the calibration stage.

The selection slice sets the F1 threshold and compares average precision and Brier score within fixed tolerances. Simpler candidates break ties under a deterministic depth-times-tree-count budget. Measured latency is reported separately because it varies by host and load. The cross-repository champion is the deployable artifact. Both selections are frozen before either test is scored. The resulting report includes precision, recall, F1, average precision, ROC-AUC, confusion matrices, Brier score, calibration bins, expected calibration error, and warmed single-row latency. [Average precision](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.average_precision_score.html) · [Probability calibration](https://scikit-learn.org/stable/modules/calibration.html)

Cross-repository testing is warm-start. Fitting, calibration, and selection exclude the test repository. At inference time its previously observed build outcomes may contribute features. The benchmark covers four public repositories, with one unseen test repository and a small calibration slice. Results have limited evidence for transfer to other projects or periods.

## Prediction API

`POST /api/organizations/{organization_id}/repositories/{repository_id}/predictions/ci-failure`

Send a CodePulse bearer token and a JSON body containing `commit_sha`. Developers, engineering managers, and administrators with current membership can score that organization's imported repository. The server supplies the prediction timestamp and constructs predictors from tenant-scoped database evidence. It excludes the target SHA's outcomes, uses only completed GitHub Actions success or failure outcomes in the previous 30 days, and honors both provider and local availability times.

| HTTP status | Meaning                                                                                                                            |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 200         | Actual model probability, classification threshold, predicted class, commit SHA, prediction timestamp, and immutable model version |
| 422         | Insufficient verified history or the commit has not been imported                                                                  |
| 503         | Model artifact is unavailable or the history exceeds the safe query bound                                                          |

Artifact checksums, feature version, and runtime library versions are validated before a model is loaded. The API persists successful scores and their provenance. Set both `CODEPULSE_MODEL_DIRECTORY` and the independently verified `CODEPULSE_MODEL_METADATA_SHA256` to override the default bundle. An approved organization deployment takes precedence over that default. XGBoost uses its native format and scikit-learn uses restricted Skops serialization. Retrain legacy Joblib bundles with the current pipeline. See [MLflow deployment and monitoring](mlops.md).

- [Measured evaluation report](../machine-learning/ci-evaluation.md)
- [Complete metrics and tuning results](../machine-learning/ci-evaluation.json)

[Read and interpret CI risk explanations](ci-explainability.md).
