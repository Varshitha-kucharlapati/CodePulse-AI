# CodePulse AI dataset exploratory analysis

This report is generated from the reproducible reference inputs. Counts describe the selected cohorts.

| Task | Rows | Observed labels | Positive fraction |
| --- | ---: | --- | ---: |
| ci | 3077 | 0=2635, 1=442 | 14.4% |
| defect | 130 | 0=65, 1=65 | 50.0% |
| test | 10 | passed=10 | 0.0% |

## Coverage

The benchmark catalog contains 332 structurally valid pairs. Of these, 65 have date-verified, ordered versions in this release.

| Task | Source | Rows | Repositories | First prediction (UTC) | Last prediction (UTC) |
| --- | --- | ---: | ---: | --- | --- |
| ci | controlled_pytest | 2 | 1 | 2026-11-27 | 2026-11-27 |
| ci | github_actions | 2275 | 4 | 2025-09-01 | 2026-04-18 |
| ci | travistorrent | 800 | 2 | 2011-04-16 | 2013-05-23 |
| defect | bugsinpy | 130 | 5 | 2015-06-26 | 2020-05-29 |
| test | controlled_pytest | 10 | 1 | 2026-11-27 | 2026-11-27 |

## Split sizes

| Task | Evaluation | Train | Validation | Test | Excluded |
| --- | --- | ---: | ---: | ---: | ---: |
| ci | chronological | 1847 | 382 | 395 | 453 |
| ci | cross_repository | 1554 | 111 | 80 | 1332 |
| defect | chronological | 86 | 28 | 14 | 2 |
| defect | cross_repository | 62 | 6 | 8 | 54 |
| test | chronological | 10 | 0 | 0 | 0 |
| test | cross_repository | 10 | 0 | 0 | 0 |

## Missing values and imbalance

- **ci** null feature counts are `prior_completed_30d` 0, `prior_failure_rate_30d` 973.
- **defect** null feature counts are `first_parent_age_hours` 3.
- **test** null feature counts are `prior_mean_duration_ms` 5, `prior_test_executions` 0, `prior_test_failure_rate` 5.
- The available current-test duration targets have median 340.5 ms and range 92–7476 ms. Missing durations: 0.
- The defect class balance is imposed by the benchmark's paired design. It cannot estimate defect prevalence.
- The controlled test runs are a coverage check. Their small sample, shared commit, and observed outcomes do not support comparative ranking evaluation.

## Data quality decisions

| Reason | Count |
| --- | ---: |
| `actions:excluded_status:cancelled` | 10 |
| `actions:missing_timestamp` | 4089 |
| `bugsinpy:invalid_bug_pair` | 1 |
| `bugsinpy:invalid_sha` | 168 |
| `ci:duplicate_build_or_job` | 30549 |
| `defect:missing_commit_evidence` | 261 |
| `defect:nonchronological_pair` | 6 |
| `travis:excluded_status:canceled` | 19 |
| `travis:excluded_status:errored` | 1935 |
| `travis:outside_reference_sample` | 3842 |
| `travis:virtual_or_mismatched_built_commit` | 12054 |

The companion `analysis.json` contains cohort quarter counts, class distributions by fold, and split exclusion reasons.
