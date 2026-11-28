# Dataset data dictionary

All output observations are UTF-8 JSON Lines. Timestamps are ISO 8601 in UTC. Numeric nulls represent unknown values. Use the keys in the `features` object as predictors.

| Shared key                               | Meaning                                                                                  |
| ---------------------------------------- | ---------------------------------------------------------------------------------------- |
| `id`                                     | Stable observation identifier used to join split membership                              |
| `source`, `source_record`                | Provider or capture type and its build, attempt, or case identifier                      |
| `repository`, `sha`                      | Canonical repository name and full commit object ID                                      |
| `prediction_at`                          | Timestamp at which the prediction is made                                                |
| `available_at`                           | Target observation timestamp, conservatively bounded where needed                        |
| `feature_observed_at`                    | Latest timestamp of any recorded historical observation used by the feature values       |
| `target`                                 | Task-specific outcome                                                                    |
| `provenance.input`, `provenance.locator` | Source file or capture receipt and record locator. The manifest contains SHA-256 hashes. |

## CI build failure

| Key                               | Meaning                                                                                                     |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `target`                          | 1 for a verified build failure, 0 for a verified pass                                                       |
| `features.prior_completed_30d`    | Number of outcomes known in the preceding 30 days for this source and repository. Excludes the current SHA. |
| `features.prior_failure_rate_30d` | Fraction of those outcomes labeled failure. Null when the count is zero.                                    |

## Defect prediction

| Key                               | Meaning                                                                                                                     |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `target`                          | 1 for the benchmark's buggy version, 0 for the fixed version of that specific bug                                           |
| `pair_id`, `paired_sha`           | Benchmark case identifier and the other version's SHA, for grouping and audit                                               |
| `features.first_parent_age_hours` | Hours between the immutable first parent Git timestamp and the current commit timestamp, if the parent strictly precedes it |
| `provenance.commit_evidence`      | Key into the pinned Git commit metadata receipt                                                                             |

`defect-catalog.jsonl` inventories structurally valid benchmark pairs and indicates whether both Git timestamps were resolved and ordered. It is an audit table.

## Test recommendation

| Key                                | Meaning                                                               |
| ---------------------------------- | --------------------------------------------------------------------- |
| `test_id`                          | Pre-collected pytest node ID or the historical JUnit identity         |
| `target`                           | `passed`, `failure`, `error`, or `skipped`                            |
| `duration_ms`                      | Observed duration of this execution, retained as an evaluation target |
| `features.prior_test_executions`   | Count of executions of this test observed strictly before prediction  |
| `features.prior_test_failure_rate` | Previous failures or errors divided by prior non-skipped outcomes     |
| `features.prior_mean_duration_ms`  | Mean of previous available durations for the same test                |

## Split files

Each row maps `id` to a `fold` of `train`, `validation`, `test`, or `excluded`. `group_sha` identifies the connected component of repeated commit SHAs and defect-pair links. `reason` records the exclusion rule.
