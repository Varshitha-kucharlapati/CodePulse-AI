# CodePulse data dictionary

Use the [detailed dataset schema](../data-processing/data-dictionary.md) for field definitions and the [feature schema reference](features.md) for serving-time availability. The frozen reference files use UTF-8 JSON Lines and UTC ISO 8601 timestamps.

| File or field                                       | Meaning and use                                                                                                                       |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `ci.jsonl`                                          | One verified CI build or attempt from a selected provider. Target is binary success or failure.                                       |
| `defect.jsonl`                                      | One member of a BugsInPy buggy/fixed pair. A fixed member is negative for that case.                                                  |
| `test.jsonl`                                        | One observed test execution. Outcome and current duration are evaluation targets.                                                     |
| `defect-catalog.jsonl`                              | Audit inventory of structurally valid benchmark pairs and their date evidence.                                                        |
| `*.chronological.jsonl`, `*.cross_repository.jsonl` | Fold and exclusion reason by observation ID. The cross-repository folds also disallow repository overlap.                             |
| `manifest.json`, `analysis.json`                    | Input and output checksums, provenance, class counts, missingness, coverage and exclusions.                                           |
| `id`, `repository`, `sha`                           | Observation identity, canonical repository and exact commit. Repeated SHAs are grouped for splitting.                                 |
| `prediction_at`, `available_at`                     | Prediction timestamp and the earliest documented or conservatively bounded availability of the target.                                |
| `feature_observed_at`, `features`                   | Latest eligible historical observation used in the row, and the allowed input fields. A numeric null represents unavailable evidence. |
| `source`, `source_record`, `provenance`             | Provider or capture identity and pointer to the input evidence verified in the manifest.                                              |

Join split assignments to task records by `id`. Use `group_sha` to audit shared commits and linked defect pairs. Never feed targets, run duration, provenance, future commits or unavailable observations into the model. A prior outcome must be known strictly before the row's prediction time. Predictive, test timing and defect label protocols are separate. [Dataset rules and provenance](datasets.md) · [Reference data and exploratory report](../data-processing/reference/)
