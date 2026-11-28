# CI build failure model evaluation

Deployable model **xgboost** (`ci-ce0be6ea86fa874b`).
Selection, calibration, and thresholds were frozen before held-out scoring.

The task covers completed GitHub Actions attempts with verified success or failure. Metrics apply to rows with at least one eligible prior outcome.
PR-AUC is average precision. ECE uses eight equal-width bins. Latency is measured single-row preprocessing and prediction on the training host in milliseconds.

## Chronological

Validation selected **decision_tree**.

| Fold | Eligible | Abstained | Repositories |
| --- | ---: | ---: | --- |
| train | 988 | 59 | actions/cache, actions/setup-node, actions/setup-python, pallets/flask |
| validation | 382 | 0 | actions/cache, actions/setup-node, actions/setup-python, pallets/flask |
| test | 354 | 39 | actions/cache, actions/setup-node, actions/setup-python, pallets/flask |

| Validation stage | Rows | Failures |
| --- | ---: | ---: |
| tune | 116 | 14 |
| calibrate | 94 | 3 |
| select | 96 | 22 |

| Candidate | Validation AP | Validation Brier | Precision | Recall | F1 | PR-AUC | ROC-AUC | Brier | ECE | TN / FP / FN / TP | p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| majority | 0.2292 | 0.1977 | 0.0000 | 0.0000 | 0.0000 | 0.1441 | 0.5000 | 0.1269 | 0.0601 | 303 / 0 / 51 / 0 | 0.046 / 0.052 |
| historical | 0.1998 | 0.1987 | 0.1441 | 1.0000 | 0.2519 | 0.2040 | 0.4295 | 0.1299 | 0.0825 | 0 / 303 / 0 / 51 | 0.030 / 0.038 |
| logistic | 0.2292 | 0.2156 | 0.1441 | 1.0000 | 0.2519 | 0.1441 | 0.5000 | 0.1359 | 0.1122 | 0 / 303 / 0 / 51 | 0.092 / 0.189 |
| decision_tree | 0.2398 | 0.2112 | 0.1441 | 1.0000 | 0.2519 | 0.1399 | 0.4628 | 0.1346 | 0.0946 | 0 / 303 / 0 / 51 | 0.099 / 0.129 |
| random_forest | 0.2561 | 0.2134 | 0.1506 | 0.9804 | 0.2611 | 0.1635 | 0.4791 | 0.1346 | 0.1031 | 21 / 282 / 1 / 50 | 2.249 / 3.180 |
| xgboost | 0.2278 | 0.2235 | 0.1527 | 0.7843 | 0.2556 | 0.1521 | 0.4911 | 0.1398 | 0.1222 | 81 / 222 / 11 / 40 | 0.657 / 1.026 |

### Test calibration for the selected model

| Bin | Cases | Mean probability | Observed failure rate |
| ---: | ---: | ---: | ---: |
| 0 | 344 | 0.0489 | 0.1453 |
| 1 | 10 | 0.1295 | 0.1000 |

## Cross Repository

Validation selected **xgboost**.

| Fold | Eligible | Abstained | Repositories |
| --- | ---: | ---: | --- |
| train | 710 | 44 | actions/cache, actions/setup-python |
| validation | 111 | 0 | actions/setup-node |
| test | 80 | 0 | pallets/flask |

| Validation stage | Rows | Failures |
| --- | ---: | ---: |
| tune | 28 | 4 |
| calibrate | 13 | 1 |
| select | 35 | 9 |

| Candidate | Validation AP | Validation Brier | Precision | Recall | F1 | PR-AUC | ROC-AUC | Brier | ECE | TN / FP / FN / TP | p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| majority | 0.2571 | 0.2228 | 0.0000 | 0.0000 | 0.0000 | 0.1250 | 0.5000 | 0.1115 | 0.0461 | 70 / 0 / 10 / 0 | 0.033 / 0.040 |
| historical | 0.2189 | 0.1929 | 0.0000 | 0.0000 | 0.0000 | 0.1882 | 0.5614 | 0.1096 | 0.0442 | 70 / 0 / 10 / 0 | 0.037 / 0.041 |
| logistic | 0.3235 | 0.2240 | 0.0000 | 0.0000 | 0.0000 | 0.1168 | 0.4221 | 0.1125 | 0.0550 | 70 / 0 / 10 / 0 | 0.188 / 0.261 |
| decision_tree | 0.3079 | 0.2106 | 0.0000 | 0.0000 | 0.0000 | 0.1250 | 0.3857 | 0.1238 | 0.1244 | 58 / 12 / 10 / 0 | 0.089 / 0.296 |
| random_forest | 0.3421 | 0.2166 | 0.0000 | 0.0000 | 0.0000 | 0.1322 | 0.4600 | 0.1162 | 0.0658 | 65 / 5 / 10 / 0 | 2.464 / 6.891 |
| xgboost | 0.3383 | 0.2130 | 0.0000 | 0.0000 | 0.0000 | 0.1188 | 0.4114 | 0.1180 | 0.0996 | 64 / 6 / 10 / 0 | 0.296 / 0.629 |

### Test calibration for the selected model

| Bin | Cases | Mean probability | Observed failure rate |
| ---: | ---: | ---: | ---: |
| 0 | 71 | 0.0462 | 0.1408 |
| 1 | 9 | 0.1392 | 0.0000 |

The deployable model detected zero held-out failures at its frozen threshold. It is an experimental score and is unsuitable as a CI gate.

The cross-repository evaluation is warm-start. Its fitted repositories are disjoint. At each prediction, past outcomes already observed in that repository may be inputs.

The companion JSON contains the full hyperparameter search, thresholds, all calibration bins, and metric values for every candidate.
