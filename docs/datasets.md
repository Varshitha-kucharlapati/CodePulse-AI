# Software failure dataset pipeline

The checked-in [reference release](../data-processing/reference/) provides three independent datasets, their split assignments, an exploratory analysis, and a checksum manifest. Rebuild it with the commands in the [pipeline README](../data-processing/README.md). The [data dictionary](../data-processing/data-dictionary.md) identifies the predictor fields, targets, and provenance fields.

## Source selection

| Source                   | Reference input and verification                                                                                                                                                                                                                                                                                  |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TravisTorrent            | January 25, 2017 archive from Figshare v1, checked against the publisher's MD5 and recorded by SHA-256. The cohort is restricted to the repositories and dates in the reference config. The published slice keeps up to the first 400 eligible builds per repository after deduplication, independent of outcome. |
| BugsInPy                 | Upstream benchmark pinned at commit `11c5f1eea954a42132cfd06bf257766a7963e0fd`, with its archive SHA-256. The reference includes Git object timing evidence for five benchmark projects.                                                                                                                          |
| GitHub Actions           | Public workflow run records from Sanusi and Faruna's versioned research dataset. The import checks the archived GitHub status and conclusion, full SHA and head SHA agreement, positive run and attempt IDs, and timestamp order.                                                                                 |
| Controlled CI and pytest | Two authorized local executions of CodePulse's PostgreSQL integration tests from the same isolated Git commit. The receipts record the commit, tree, collection and completion times, lock checksum, exit code, and sanitized JUnit checksum.                                                                     |

The archive import uses Beller, Gousios, and Zaidman's historical CI data and Sanusi and Faruna's public workflow data. Consult their releases for attribution and terms. [TravisTorrent archive](https://doi.org/10.6084/m9.figshare.19314170.v1) · [Field definitions](https://testroots.github.io/travistorrent-site/page_dataformat/) · [GitHub Actions research dataset](https://doi.org/10.17632/mggwn7rj9f.1) · [Data article](https://doi.org/10.1016/j.dib.2026.113128) · [BugsInPy](https://github.com/soarsmu/BugsInPy/tree/11c5f1eea954a42132cfd06bf257766a7963e0fd)

The Actions cohort in this release comes from the frozen research snapshot. A fresh REST spot check encountered the anonymous rate limit. The optional REST collector saves bounded, paginated public snapshots with full SHAs and run attempt metadata. Place them in `reference-inputs/github/` for preprocessing. Use a separate input directory for new experiments to preserve the reference output hashes.

```sh
python -m codepulse_dataset github --repository actions/setup-python \
  --since 2026-04-01T00:00:00Z --until 2026-04-02T00:00:00Z \
  --output .dataset-work/setup-python.json
```

The collector accepts an optional `CODEPULSE_DATASET_GITHUB_TOKEN` from its environment, stops on rate limits, follows only GitHub API pagination links, and stops if a date slice reaches GitHub's search cap. It saves the fields needed for outcomes and provenance. [GitHub workflow-run REST API](https://docs.github.com/en/rest/actions/workflow-runs)

## Point-in-time and label rules

**CI failure prediction.** A Travis row supplies the build-level label only when the API outcome is `passed` or `failed` and its trigger and built SHAs agree. The archive is job-grained, so agreeing rows collapse into one build. The event timestamp comes from the archive's build-trigger field. The dump lacks a verified completion timestamp. Its publication timestamp is a conservative label-availability bound, so Travis outcomes cannot become pre-event historical features in this release. The GitHub rows use run start as the prediction timestamp and the last recorded update of the completed run as a conservative available-at bound. Use only completed `success` and `failure` attempts. Cancelled, errored, skipped, neutral, ambiguous, and incomplete statuses are excluded. Prior features use outcomes available strictly before prediction and exclude every run of the current SHA.

**Defect prediction.** The positive and negative rows are the buggy and fixed versions of a particular BugsInPy case. A fixed version is a negative for that case. The benchmark does not establish general absence of defects. The pipeline requires both full SHAs in the benchmark and both commits in the checked repository history. Identical, unavailable, and nonchronological pairs are excluded. This release uses the benchmark's published labels and verifies Git metadata. It does not rerun the benchmark regression tests. The fix commit timestamp is used as the earliest retrospective label-maturity boundary, while the benchmark itself was curated later. The only feature is the strictly earlier first-parent age. No fix patch, candidate pair metadata, regression test name, or benchmark label is used as a predictor.

**Test recommendation.** Controlled pytest candidates come from a separate collection step before the execution starts. A historical JUnit observation without a pre-run roster can enter evaluation only once its test identity has been observed previously. JUnit supplies the target outcome and duration. Previous completed observations of the same test supply its historical features. The current run's test result and duration are never inputs. Missing duration remains null. Ambiguous repeated identities within one run are excluded. For a GitHub JUnit import, use a capture sidecar of kind `github_actions_junit`, with an authorization reference, a matching `run_id` in `ID:ATTEMPT` form, the verified run's SHA and start time, an artifact observation time at or after the verified run update, and the JUnit SHA-256.

The pipeline rejects unapproved feature keys and invalid labels, repositories, SHAs, timestamps, feature types, or defect pairs. Duplicate CI observations agree on SHA, times, and outcome before collapsing. Conflicts are excluded. Missing required label evidence produces an exclusion count. Unknown feature values remain null. Fit any imputer, encoder, class weights, or resampling step on training data only. Synthetic fixtures exercise the implementation and are excluded from the reference data.

## Evaluation

The chronology splits use explicit UTC cutoff dates. Training and validation observations need labels available before the next fold starts. Commit SHAs group repeated builds and test executions across repositories. The two SHAs of a defect pair join the same connected component. Groups crossing split boundaries are excluded.

The cross-repository plan additionally assigns disjoint repositories to training, validation, and test. It retains the same chronology. Historical observations from an evaluation repository may warm up its features before prediction. This measures transfer to a new repository with available history. For a cold-start comparison, mask repository history features on evaluation rows.

| Task                 | Evaluation protocol                                                                                                                                                                                                                                                                                                                                                                        |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| CI build failures    | Report PR-AUC, precision, recall, and balanced accuracy with a threshold selected in validation. Stratify by CI provider and report prevalence and a constant-score baseline.                                                                                                                                                                                                              |
| Defect pairs         | Report pairwise accuracy, scoring a tie as half credit. Also report macro-averaged pairwise accuracy across repositories. The case-control design cannot estimate population defect prevalence.                                                                                                                                                                                            |
| Test recommendations | Rank tests per build from a pre-prediction roster. On held-out builds with observed failures, report recall@k and cumulative executed duration to the first failure. Report coverage for unobserved candidates and exclude skipped tests from failure denominators. The reference controlled cohort contains one repository and one commit and cannot support a held-out ranking estimate. |

Use the [exploratory report](../data-processing/reference/analysis.md) and its companion `analysis.json` to check class support and coverage before comparing models. An empty fold or fold without positive examples has no comparative metric for the affected task.

## Repeat controlled collection

Use a committed revision you are authorized to test. Build the offline [test sandbox](security-review.md#isolated-pytest) first. The collector uses Git objects for the selected commit and sends them to two disposable containers. Tests that require database or network access need a separately authorized isolated environment. The older CodePulse PostgreSQL observations remain available as frozen receipts. On Windows, use the project's Python executable and run from the repository root after setting the data-processing module path.

```sh
python -m codepulse_dataset pytest --checkout /path/to/authorized/checkout \
  --repository codepulse/controlled --authorization "approved experiment reference" \
  --output .dataset-work/new-capture tests/test_example.py
```

The collector records actual observations. It strips hostnames, stack traces, stdout, and other unnecessary JUnit fields from the reference receipts. New executions produce new identifiers, timestamps, and durations. Use the frozen receipts when reproducing the published dataset byte for byte.
