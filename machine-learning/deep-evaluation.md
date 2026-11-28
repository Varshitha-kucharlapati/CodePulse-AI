# Frozen code embeddings experiment

Encoder `huggingface/CodeBERTa-small-v1` at revision `e93b5898cff07f03f1c1c09cde284d1b85962363`.
Execution device **cpu**.
**Retain the existing structured model.** The embedding model did not meet the prespecified benefit criteria.

The reference commit and repository split assignments remain unchanged. Within each stage the experiment takes a fixed hash-ordered sample and retains only cases with local, eligible text diffs. All compared models are scored on the exact same retained test rows.
Matched baselines are refitted on the matched training cohort. Existing full-fit baselines are reproduced using their original training and validation folds.

## Chronological

| Stage | Attempted | Matched | Unique commits |
| --- | ---: | ---: | ---: |
| calibrate | 45 | 28 | 13 |
| select | 50 | 41 | 15 |
| test | 90 | 33 | 15 |
| train | 150 | 122 | 29 |
| tune | 40 | 33 | 17 |

| Comparison | Precision | Recall | F1 | PR-AUC | ROC-AUC | Brier | ECE | p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| matched fusion | 0.0909 | 1.0000 | 0.1667 | 0.0909 | 0.5000 | 0.0857 | 0.0552 | 73.913 / 77.753 |
| matched logistic | 0.0909 | 1.0000 | 0.1667 | 0.0909 | 0.5000 | 0.0857 | 0.0552 | 0.094 / 0.138 |
| matched xgboost | 0.0909 | 1.0000 | 0.1667 | 0.1008 | 0.4944 | 0.0856 | 0.0430 | 0.324 / 0.400 |
| full-fit logistic | 0.0909 | 1.0000 | 0.1667 | 0.0909 | 0.5000 | 0.0861 | 0.0590 | 0.092 / 0.148 |
| full-fit xgboost | 0.0500 | 0.3333 | 0.0870 | 0.0760 | 0.2722 | 0.0889 | 0.0748 | 0.331 / 0.444 |

Matched test support is 33 attempts with 3 failures.

Fusion's frozen calibration mapped its scores to a constant probability.

## Cross Repository

| Stage | Attempted | Matched | Unique commits |
| --- | ---: | ---: | ---: |
| calibrate | 13 | 0 | 0 |
| select | 35 | 35 | 3 |
| test | 80 | 69 | 13 |
| train | 150 | 124 | 19 |
| tune | 28 | 23 | 2 |

| Comparison | Precision | Recall | F1 | PR-AUC | ROC-AUC | Brier | ECE | p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| matched fusion | 0.0370 | 0.1000 | 0.0541 | 0.1080 | 0.3076 | 0.1451 | 0.1340 | 74.277 / 82.568 |
| matched logistic | 0.0000 | 0.0000 | 0.0000 | 0.1335 | 0.3847 | 0.2631 | 0.3718 | 0.090 / 0.130 |
| matched xgboost | 0.1562 | 0.5000 | 0.2381 | 0.1511 | 0.5220 | 0.2314 | 0.2654 | 0.275 / 0.320 |
| full-fit logistic | 0.0000 | 0.0000 | 0.0000 | 0.1212 | 0.3525 | 0.1297 | 0.0746 | 0.092 / 0.154 |
| full-fit xgboost | 0.0000 | 0.0000 | 0.0000 | 0.1283 | 0.3678 | 0.1365 | 0.1218 | 0.296 / 0.444 |

Matched test support is 69 attempts with 10 failures.

The matched calibration slice lacked both classes. Matched candidates used their raw probability scores.

## Compute and memory

| Phase | Wall seconds | Process CPU seconds | Peak RSS MiB | RSS increase MiB |
| --- | ---: | ---: | ---: | ---: |
| git_collection | 5.463 | 2.281 | 135.5 | 4.8 |
| encoder_load | 8.259 | 7.016 | 687.9 | 550.8 |
| embedding_extraction | 5.419 | 10.406 | 746.2 | 58.4 |

The frozen encoder processed 7678 tokens across 79 distinct diffs and has 82860288 parameters.
Warmed inference times include structured preprocessing and, for fusion, tokenization and fresh encoding. They exclude Git reads and model startup.
RSS is sampled for the whole experiment process. Encoder load overhead is measured after the structured baselines fit. Parent CPU time excludes Git child processes.

The companion JSON contains calibration bins, confusion matrices, model fit resource usage, exclusion reasons, and the decision criteria.
