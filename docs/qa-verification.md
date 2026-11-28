# CodePulse QA verification

## Test matrix

| Area                   | Verified behavior                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Database and API       | Migration round trip, persistence, scoped foreign keys, tenant isolation, OpenAPI authentication contracts, validation, empty resources, and safe responses when the database cannot be reached.                                                                                                                                                                                                                                                                                           |
| GitHub                 | Real public repository metadata lookup and connection, plus controlled tests for unavailable repositories, upstream errors, throttling, pagination, webhook delivery and signature checks, replay deduplication, artifacts, sync jobs, and Unicode source and PR data.                                                                                                                                                                                                                     |
| Static analysis        | Real Git comparisons, unavailable and empty checkouts, unsupported files, binary files, syntax errors, dependency graphs, cycles, and test relationships.                                                                                                                                                                                                                                                                                                                                  |
| ML and features        | Dataset and split checks, feature schema and training-serving consistency, temporal leakage prevention, XGBoost scores compared with the native estimator and calibration, consistent SHAP output, and behavior when model files are absent. Retraining and deployment approval are covered by the MLflow integration tests.                                                                                                                                                               |
| Test optimization      | Budget and mandatory-test behavior, deterministic ranking, flaky test history, and immunity to observations at or after the prediction cutoff.                                                                                                                                                                                                                                                                                                                                             |
| Browser and components | All current sidebar destinations and public navigation, keyboard and mobile navigation, registration and password change, identity and organization forms, repository connection and sync, build/PR/notification filters, source analysis, graph tools, prediction and explanation views, test planning, release diagnosis, and model and service controls. Independent React tests cover sorting, search, pagination, confirmations, error recovery, authentication and repository input. |
| Security               | Authentication, authorization, webhook, and security regressions run with the backend suite. Browser checks include protected links, absence of stored tokens, session revocation, and rendering imported markup as literal text.                                                                                                                                                                                                                                                          |
| Performance            | Local time ceilings for warm model inference, 1,500-test budget optimization, and a dependency graph from a 24-module Git repository.                                                                                                                                                                                                                                                                                                                                                      |

## Fixes confirmed by testing

- The optimizer used every supplied test observation. It now ignores observations at or after the evaluation timestamp and tolerates dependencies outside the impacted module set.
- The repository form could truncate names with extra path segments. It now validates the complete `owner/name` input before sending a connection request.
- An initial live sync encountered a Windows PostgreSQL database created with a legacy encoding. Disposable databases now use UTF-8 explicitly, readiness rejects unsupported encodings, and sync integration verifies a Unicode commit message, PR title, and patch.

## Run the checks

Run from the repository root with PostgreSQL and the native or Compose app available. On Windows PowerShell, set environment flags with `$env:NAME='1'` and use `.venv/Scripts/python` for the local Python environment.

Playwright uses its Chromium install by default. On Windows, set `$env:PLAYWRIGHT_CHANNEL='msedge'` to run against an installed Microsoft Edge.

```sh
CODEPULSE_TEST_POSTGRES=1 python -m pytest -q -rs
npm run test:components -w frontend
npm run test:e2e -w frontend -- --workers=1
npm run lint
npm run build
```

Use `CODEPULSE_TEST_GITHUB_LIVE=1` for the public GitHub checks when the provider quota permits. To collect performance timings in a report, run `python -m pytest -m performance -o junit_family=legacy --junitxml=<output>` and inspect the reported properties. The timings describe this machine and workload. They are regression checks rather than production capacity estimates.

## Verification boundaries

The browser suite opens every current workspace page and exercises the actions listed in the matrix. Some integration responses are controlled fixtures. This pass does not certify every conditional control, browser, data permutation, permission combination, or deployment configuration. The Docker sandbox runtime needs a working Docker daemon. Live private GitHub App and OAuth certification also require authorized credentials.

## Final results

| Suite                                                 | Passed | Failed | Skipped |
| ----------------------------------------------------- | -----: | -----: | ------: |
| Python with PostgreSQL and live GitHub checks enabled |     72 |      0 |       2 |
| React components                                      |      7 |      0 |       0 |
| Playwright on Microsoft Edge                          |     18 |      0 |       0 |

Ruff, frontend lint, TypeScript and the production build passed. Live public GitHub metadata lookup and connection passed. The full live sync comparison was skipped with 16 anonymous requests remaining against its 58-request budget. The Docker sandbox runtime test was skipped because no local Docker engine was available.

Measured on this workstation during the final Python run:

| Workload                                                                    | Measured | Test ceiling |
| --------------------------------------------------------------------------- | -------: | -----------: |
| Warm inference, 80 calls, p95                                               |  1.74 ms |       100 ms |
| Optimize a 1,500-test inventory                                             | 53.47 ms |     3,000 ms |
| Build a dependency graph across two revisions of a 24-module Git repository |  11.68 s |         25 s |
