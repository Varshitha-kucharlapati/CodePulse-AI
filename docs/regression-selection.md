# Regression test selection and testing budgets

An authenticated organization member can POST to
`/api/organizations/{organization_id}/repositories/{repository_id}/regression-selection`.
Configure the repository Git mirror as described in [source analysis](source-analysis.md).
Supply `base_sha`, `head_sha`, and a positive `budget_ms`. Optional inputs include
`unknown_duration_ms` (30 seconds by default), `mandatory_test_ids`, `critical_modules`,
and `historical_coverage`. Each coverage record contains `test_id`, `sha`,
`available_at` with a timezone, and a list of dotted Python `modules`. Submit coverage
from a prior commit that was already available when requesting the recommendation.
The API labels this coverage as caller supplied. The most recent record for each test
provides module-level coverage evidence.

Use the IDs from `selected` or `unselected` to configure mandatory tests. Imported
cases use database IDs. Untracked Python tests use static pytest node IDs when the
engine recognizes a test function or a conventional test class. Otherwise the
fallback selector is the test file. Static discovery can miss plugin-generated
tests and parameterized instances. Imported test inventory can include cases from
older revisions. Run inventory reconciliation in the test runner where exact
collection is required.

The engine reads up to 100 available completed observations per test within
the repository. History excludes the requested head SHA, skipped outcomes and
observations unavailable as of request time. The serial duration estimate is the
maximum of the five latest timed observations with a 1 ms floor or the configured
fallback. Mixed pass/fail observations on the same SHA flag possible flakiness.
Outcome consistency is the fraction of observed SHAs without mixed outcomes. Build
configuration, retries and artifact duplication can affect this signal.

Mandatory tests are reserved first. An infeasible mandatory set returns
`mandatory_budget_infeasible` with the required estimated time. The remaining
budget is allocated greedily by marginal utility per estimated millisecond.
Utility combines recent failures, observed failure frequency, change impact,
module criticality and incremental historical coverage. Already covered modules
give no incremental coverage reward. Weak evidence or missing critical coverage
can flag wider testing and return an estimated full inventory budget for a second
request. Actual time can exceed the estimate. CI process startup, setup and
parallel-run overhead require their own budgets.

The released dataset contains ten verified timed test results and zero test failures.
The API returns `deterministic_dependency_heuristic` with a null failure probability.
The optimizer can consume probabilities from a future validated test-level predictor.
A test-level model requires verified passing and failing outcomes across enough
chronologically separated commits for training and evaluation.

## Reproduce the evaluation

From the repository root with project and test dependencies installed, run:

```text
python -m backend.regression.evaluation --output machine-learning/regression-evaluation.json
```

Historical replay used a 3,000 ms budget and a 1,000 ms fallback per unknown test.
The first run had no prior inventory. Both runs shared the same SHA, so the second
run had five known candidates and zero eligible prior outcomes for estimating
duration or failure frequency. The heuristic selected three tests estimated at
3,000 ms that actually consumed 6,273 ms. Both runs recorded only passes, so failure
detection and time-to-first-failure estimates are unavailable.

The controlled experiment creates a temporary Git repository, runs six pytest tests
on a clean revision, then runs the complete suite against three independent code
changes. A Python call profiler measures module coverage and pytest JUnit reports
assertion outcomes and test-call durations. Each budgeted method replays its order
against the same measured suite outcomes. Setup, process startup and order effects
are outside these measurements. The fixture deliberately varies test durations and
uses an estimated 75 ms serial budget. All budgeted methods reserve the same
mandatory smoke test. Running all tests is the unconstrained reference.

| Method                       | Failures detected | Mean test time | Mean time to first failure | Mean test-cost reduction | Missed failures | Mean critical coverage |
| ---------------------------- | ----------------: | -------------: | -------------------------: | -----------------------: | --------------: | ---------------------: |
| All tests                    |              100% |         287 ms |                   158.7 ms |                       0% |               0 |                   100% |
| Budget optimizer             |               40% |          58 ms |                    30.5 ms |                   79.79% |               3 |                   100% |
| Random, 20 seeds             |               40% |        65.0 ms |                    35.8 ms |                   77.36% |       60 of 100 |                    70% |
| Shortest test first          |               40% |          58 ms |                    35.5 ms |                   79.79% |               3 |                   100% |
| Historical failure frequency |               40% |          58 ms |                    30.5 ms |                   79.79% |               3 |                   100% |
| Dependency only              |               60% |        61.7 ms |                    43.3 ms |                   78.54% |               2 |                 83.33% |

Detection is pooled across five failures, or 100 opportunities across the random
seeds. First-failure times average only runs that detected a failure. Critical
coverage averages the measured fraction of two named critical modules exercised
per run. The optimizer gave historical critical coverage high weight and missed
the inventory regression that dependency-only ranking caught. These three small
scenarios leave production cost and failure detection benefits unestablished.
The [raw report](../machine-learning/regression-evaluation.json) includes selections,
observed durations, and per-scenario results.

A local rerun on 28 November 2026 reproduced the five failures and the selections
for the budget optimizer and dependency-only baseline. The optimizer detected two
failures and the dependency-only baseline detected three. Measured durations varied
slightly from the published run.
