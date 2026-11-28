# CodePulse AI pre-Phase-16 audit

Audit date **27 November 2026**. Scope covered the current repository, local
Windows and Docker runtimes, the published dataset and model artifacts,
documented versioned APIs, and the browser interface. Live public GitHub
checks and fixture-based tests are identified separately.

**Readiness decision**. The tested application can support supervised
engineering evaluation. The deployed model and release thresholds are
unsuitable for production release gating. The held-out score detected **0
of 10 failures**, and the optimizer missed failures under its tested budget.
Phase 16 was left unstarted.

## Status by phase

| Phase                           | Audit status                            | Verified behavior and retained limits                                                                                                                                                                                                                                                     |
| ------------------------------- | --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Foundation                   | Working locally                         | React, FastAPI, PostgreSQL, Compose, local Windows readiness, logging, frontend build and API readiness.                                                                                                                                                                                  |
| 2. Database                     | Working                                 | Alembic upgrade and downgrade, repository identity, persistence, scoped roles and tenant isolation on disposable PostgreSQL. Recipient-level notification isolation was tightened.                                                                                                        |
| 3. Authentication and roles     | Partial external verification           | Password login, registration, logout, cookie rotation, token replay handling, Argon2, RBAC, rate limits, audit events and organization isolation passed. GitHub OAuth state and PKCE exercised with a stubbed exchange. Live OAuth sign-in requires an authorized OAuth app.              |
| 4. GitHub integration           | Partial                                 | Live public repository metadata, branch heads, commit SHA and timestamps, patch, pull request and workflow outcome matched independent REST reads. A Flask import hit the anonymous rate limit. Private installation credentials, expired artifacts and full coverage vary by repository. |
| 5. Datasets and provenance      | Working for the released datasets       | All published output checksums reproduced from pinned raw inputs. CI, defect-pair and test datasets remain separate. The test dataset has zero failed tests and cannot support a trained ranking model.                                                                                   |
| 6. Source analysis              | Working for supported Python sources    | Tested file churn, changed functions, skips for invalid or unsupported inputs, persistence and live Flask source. The service requires a configured local checkout or bare mirror.                                                                                                        |
| 7. Feature engineering          | Working with limited live feature scope | Shared schema, availability validation, frozen preprocessing and test cases for temporal leakage. The CI model deployment supplies prior build evidence and leaves other unsupported live features missing.                                                                               |
| 8. CI prediction                | Working as an experiment                | Reconstructed XGBoost artifact and independently recomputed metrics. Artifact-backed scores, model version and feature snapshots persist. Generalization and recall remain inadequate for gates.                                                                                          |
| 9. Code embeddings              | Experimental                            | CPU CodeBERTa comparison rerun. It failed its benefit criteria. GPU behavior and broader applicability remain unverified.                                                                                                                                                                 |
| 10. Dependency graph and impact | Working within static Python scope      | Verified cycle detection, module relationships, reverse impact traversal and associated tests. Fixed one false package self-cycle. Dynamic imports and runtime relationships remain partial.                                                                                              |
| 11. Test selection              | Partial                                 | The deterministic selector respects estimated budgets and returns wider-testing caveats. Historical durations now include usable completed imports with missing end times. There is no validated test-level probability model and wall-clock timing can exceed estimates.                 |
| 12. Explainability              | Working for deployed XGBoost            | TreeSHAP baseline and contributions reconstruct the raw score. The model link and fitted calibrator reconcile to the returned probability. API persists the explanation and the UI renders its signed values.                                                                             |
| 13. Release risk and diagnosis  | Partial                                 | Verified observed failures, side-by-side release evidence, and hypothesis ranking. Default probability bands failed the historical check. Logs and coverage evidence can be absent, and diagnosis requires human confirmation.                                                            |
| 14. Versioned API and worker    | Working locally                         | Inspected the OpenAPI inventory, checked every documented operation's entry contract, and exercised persistence, authorization, active-job deduplication, worker completion, interrupted claims and notifications.                                                                        |
| 15. Frontend                    | Working for tested workflows            | Mounted all 17 protected workspace pages and exercised public landing, login, and registration. Verified representative workflows, theme, desktop and mobile navigation, paging, search, and recovery states. Private and live OAuth paths use the limitations above.                     |

## Verification results

| Check                                                        | Observed result                                                                                                                                                                                            |
| ------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python and PostgreSQL suite                                  | 48 passed, one opt-in live GitHub test skipped in the default run.                                                                                                                                         |
| Separate live GitHub public check                            | One passed. The separate Flask workflow encountered the anonymous quota.                                                                                                                                   |
| Browser suite in Edge                                        | 11 passed. Includes all protected pages, authorization redirects, mobile and keyboard navigation, and loading, error, retry, and empty states.                                                             |
| Frontend lint, TypeScript, Vite, and changed-file formatting | Passed.                                                                                                                                                                                                    |
| Python lint, formatting, and installed-package consistency   | Passed.                                                                                                                                                                                                    |
| PostgreSQL migration and schema                              | Alembic 0007 applied. Schema check found no new upgrade operations. Disposable database round trip passed.                                                                                                 |
| Compose and native Windows startup                           | API, web and PostgreSQL healthy. Worker running. Native Windows readiness returned HTTP 200 with the database up.                                                                                          |
| Dependency advisories                                        | Python production scan reported 36 entries across three packages before upgrades, including duplicate advisory entries. The production lock rescan and npm audit each reported zero known vulnerabilities. |
| Data and model reproducibility                               | All reference data output hashes and all six deployed model artifacts matched. Predictive and calibration metrics matched.                                                                                 |
| Known test warning                                           | Starlette's test client still accepts the installed httpx transport with a deprecation warning.                                                                                                            |

## Model and data verification

- Rebuilt from the checksum-pinned TravisTorrent, public GitHub Actions
  archive, BugsInPy inputs and controlled receipts. Output hashes matched the
  reference release. The CI dataset contains 3,077 attempts, including 2,275
  GitHub Actions, 800 TravisTorrent, and two controlled attempts. It has 442
  failures. The defect dataset has 130 rows from 65 buggy/fixed pairs. The
  historical test subset has ten timed passes and zero failures.
- The published model was refit using only the eligible GitHub Actions
  subset. All six deployed artifact files were byte-identical, including
  fitted model, preprocessor, schema, configuration, global importance and
  metadata. The regenerated evaluation matched all reported predictive and
  calibration metrics. Measured wall-clock latency varies by run.
- Inspected the actual SHA sets across folds and found no overlap. Verified
  that populated feature timestamps precede prediction time for the 2,275
  GitHub Actions feature rows. The shared feature engine excludes outcomes
  for the predicted SHA and filters evidence by its observed time. Fit,
  tuning, calibration, threshold selection and test scoring use their
  designated partitions. The cross-repository evaluation is warm-start
  because it can use prior outcomes from the held-out repository.
- Inspected the inference and UI paths. CI probability comes from the loaded
  artifact. The fallback test selector emits null test-level probabilities.
  Random selection occurs in the offline optimizer baseline. Dashboard
  charts and counts derive from API responses or the explicitly labeled
  fetched page. Browser fixtures remain in the test tree.
- Global importance for the shipped model is nonzero only for prior build
  count and prior failure rate. The audit verified contribution
  reconciliation against the actual persisted score. SHAP reports model
  associations and cannot establish failure causes.

### Held-out CI evaluation

Cross-repository test used 80 Flask attempts, of which 10 failed.
Chronological test used 354 eligible attempts, of which 51 failed.

| Evaluation and candidate                         | PR-AUC | ROC-AUC |  Brier | Recall | TN / FP / FN / TP |
| ------------------------------------------------ | -----: | ------: | -----: | -----: | ----------------- |
| Unseen repository, majority                      | 0.1250 |  0.5000 | 0.1115 | 0.0000 | 70 / 0 / 10 / 0   |
| Unseen repository, historical rate               | 0.1882 |  0.5614 | 0.1096 | 0.0000 | 70 / 0 / 10 / 0   |
| Unseen repository, logistic regression           | 0.1168 |  0.4221 | 0.1125 | 0.0000 | 70 / 0 / 10 / 0   |
| Unseen repository, decision tree                 | 0.1250 |  0.3857 | 0.1238 | 0.0000 | 58 / 12 / 10 / 0  |
| Unseen repository, random forest                 | 0.1322 |  0.4600 | 0.1162 | 0.0000 | 65 / 5 / 10 / 0   |
| Unseen repository, shipped XGBoost               | 0.1188 |  0.4114 | 0.1180 | 0.0000 | 64 / 6 / 10 / 0   |
| Chronological, validation-selected decision tree | 0.1399 |  0.4628 | 0.1346 | 1.0000 | 0 / 303 / 0 / 51  |

The shipped model's unseen-repository precision and F1 were zero at the
frozen threshold. Its expected calibration error was 0.0996. The
chronological tree's full recall came with a positive classification on
every evaluated attempt. The full reports contain candidate calibration,
thresholds, latency and the model selection procedure.
[Published CI evaluation](../machine-learning/ci-evaluation.md)

Release-band reproduction matched the checked-in artifact byte for byte.
The low probability band contained **all 10 failures in 66 cases**.
Moderate and high bands contained zero failures in 8 and 6 cases,
respectively. The running policy flags this ordering failure and withholds
probability-driven low and high categories for that configuration.

The rerun of the CPU embedding experiment matched the evaluated cohorts.
Its matched fusion PR-AUC was 0.0909 chronologically and 0.1080 on the
held-out repository. Matched XGBoost reached 0.1008 and 0.1511. The encoder
increased observed process RSS by about 553 MiB and failed the benefit gate
on both plans. [Embedding evaluation](../machine-learning/deep-evaluation.md)

## Workflow evidence

### Complete controlled integration

A PostgreSQL integration test completed login, connection, worker import,
commit retrieval, source comparison against actual local Git commits,
artifact-backed scoring, dependency impact, test recommendation and
retrieval of the saved TreeSHAP explanation. Only the GitHub HTTP boundary
was stubbed. A completed imported run with an absent end timestamp and a
prior SHA available through verified provider metadata supplied one
25 ms failed-test observation. The optimizer selected the test within
the 25 ms estimate. Repeating the identical import preserved the build and
test observation timestamps.

### Live public evidence

- The existing public integration check against
  `actions/hello-world-javascript-action` passed. It independently compared
  stored branch head, commit timestamps, a patch, pull request data and a
  historical workflow outcome with the GitHub REST API.
- The Flask workflow ran through login, live GitHub connection, queued sync,
  target commit retrieval and API source comparison. It imported seven
  commits, four branches and 17 changed files before the anonymous quota
  prevented the workflow scan. The prediction endpoint returned 422 with
  `no_verified_prior_build_outcome_in_window`; this was a correct abstention.
  The live Flask run did not produce a full risk report.
- A direct analysis of the same two public Flask Git objects found a
  complete comparison of `src/flask/app.py`, one changed module
  `flask.app`, 69 affected modules, 39 associated test modules, and zero
  parser gaps. Static impact does not establish runtime coverage.

The v1 OpenAPI census exercised **50 operations across 45 paths**. All
**41 authenticated operations** rejected an unauthenticated request. The
remaining nine matched their health, provider-configuration, or auth
entry contracts. Existing integration tests cover successful and failing
operations for the main workflows and authorization cases. This census
does not enumerate every parameter combination or provider failure mode.

## Issues fixed during the audit

| Finding                                                                                                                               | Repair and regression evidence                                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Completed GitHub runs can lack an exact finish timestamp, excluding valid prior test durations.                                       | The optimizer now uses conservative recorded availability for completed runs and validates the verified provider SHA when the local commit link is absent. It still excludes the target SHA. The integrated test uses that case. [GitHub workflow run contract](https://docs.github.com/en/rest/actions/workflow-runs?apiVersion=2022-11-28)                                                          |
| Identical repeat imports rewrote availability timestamps.                                                                             | Compare the values before applying conflict updates. Repeat sync keeps the original history timestamps for unchanged records.                                                                                                                                                                                                                                                                         |
| An unresolved package export was interpreted as a self-cycle.                                                                         | Keep unresolved package-local imports as unresolved. The test checks the graph has no fabricated edge or cycle from that export.                                                                                                                                                                                                                                                                      |
| Missing keyed results from a GitHub page could surface as an unstructured exception.                                                  | The client now routes missing or invalid page collections through its existing invalid-upstream handling.                                                                                                                                                                                                                                                                                             |
| The Windows default event loop could fail database readiness with the separate asynchronous pool.                                     | Readiness now checks the same SQLAlchemy engine used by API requests. Verified normal and failed checks, including the documented Windows entry point.                                                                                                                                                                                                                                                |
| A v1 build-test endpoint used a weaker role check than the existing policy.                                                           | Both endpoints now share the test-execution role allowlist. The role-matrix test checks the aligned responses.                                                                                                                                                                                                                                                                                        |
| Notification visibility was organization-wide at the database layer and read-only members could fail to update their own read status. | Migration 0007 adds recipient-scoped row policies and a read-status-only write grant. Integration tests check recipient access and sibling-member isolation.                                                                                                                                                                                                                                          |
| Dependency scan identified outdated FastAPI/Starlette, PyJWT and python-dotenv pins.                                                  | Regenerated application and test locks with FastAPI 0.165.0, Starlette 1.10.0, PyJWT 2.15.1 and python-dotenv 1.2.4. The rescanned backend lock had zero known findings. [FastAPI release notes](https://fastapi.tiangolo.com/release-notes/) · [Starlette advisory](https://github.com/advisories/GHSA-82w8-qh3p-5jfq) · [python-dotenv advisory](https://github.com/advisories/GHSA-mf9w-mj56-hr94) |
| Published evaluation metadata omitted the global-importance checksum already present on the artifact.                                 | Synchronized that field. Previously measured latency and model metrics are preserved.                                                                                                                                                                                                                                                                                                                 |

## Test-selection experiment

The reference test training set still has no failure labels. The selector
used its deterministic heuristic. In this audit's three controlled pytest
scenarios, the 75 ms estimated budget selected tests that detected 2 of 5
failures, averaging 58.7 ms of measured execution. Dependency-only ranking
detected 3 of 5 at 66.3 ms average. The full suite detected all five and
averaged 289.3 ms. In historical replay, a 3,000 ms estimate consumed
6,273 ms on one run. The scheduler enforces the sum of estimated costs,
and elapsed execution can overrun.

## Verified, partial and unavailable features

- **Verified workflows** include local account access and role checks,
  PostgreSQL persistence and migrations, worker deduplication and recovery,
  public GitHub ingestion, supported Python analysis, static impact,
  artifact-backed CI scoring and stored explanations.
- **Partially verified or advisory** areas include live private OAuth and
  GitHub App integration, unavailable historical artifacts, code coverage,
  test prioritization, and release diagnosis. These use explicit gaps or
  abstention states.
- **Unavailable for production use** are a validated test-level probability
  model, embedding-based production inference, prediction intervals,
  confirmed automated diagnosis, and probability-driven deployment gates.
  The current CI model's held-out recall and the release bands require
  stronger evidence before either can support unattended decisions.

## Remaining limitations

- Live private GitHub App and real OAuth verification require authorized
  credentials. The client blocks cross-host API pagination and does not
  forward GitHub tokens to artifact storage. Covered by provider fixtures.
- Connecting a repository imports metadata. Static analysis also needs the
  separate, operator-configured Git object store. Public API quotas, runs
  with unavailable artifacts, and historical gaps limit end-to-end evidence.
- Test recommendation scores and release classification remain advisory.
  Independent timing enforcement would require a test runner or CI job
  timeout. The optimizer accepts caller-supplied coverage history and does
  not execute production tests. A confirmed diagnosis still requires human
  investigation.
- No deployment-wide penetration test, operating-system advisory scan, or
  production load test was performed. The dependency result covers the
  production Python and Node manifests and the advisory feeds at audit time.
- The optional embedding experiment remains separate from production. Current
  results do not establish generalization to additional repositories or
  support a test-level failure model. No validated per-prediction confidence
  intervals exist.
- A starting Git commit was unavailable in this checkout. File changes are
  listed below from the audit's edits.

## Run and reproduce

From the project root:

```powershell
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:8000/api/v1/health/ready
$env:CODEPULSE_TEST_POSTGRES = '1'
.venv/Scripts/python.exe -m pytest -q
$env:PLAYWRIGHT_CHANNEL = 'msedge'
./node_modules/.bin/playwright test --config frontend/playwright.config.ts --workers=2
npm run lint
npm run build
```

On Linux, activate the project Python environment, export
`CODEPULSE_TEST_POSTGRES=1`, and use the same Compose, pytest and npm
commands. Omit `PLAYWRIGHT_CHANNEL` when using a Playwright-installed
Chromium. The web app runs at [localhost:5173](http://localhost:5173/) and
the API schema at [localhost:8000](http://localhost:8000/api/v1/docs).
See [setup](setup.md) for environment configuration.

```powershell
$env:PYTHONPATH = Join-Path $PWD 'data-processing'
.venv/Scripts/python.exe -m codepulse_dataset verify --output data-processing/reference
.venv/Scripts/python.exe -m codepulse_dataset build --output .dataset-work/audit/dataset
.venv/Scripts/python.exe -m backend.prediction.training --artifact .dataset-work/audit/model --report .dataset-work/audit/model-report
.venv/Scripts/python.exe -m backend.regression.evaluation --output .dataset-work/audit/regression-evaluation.json
.venv/Scripts/python.exe -m backend.release.validation --output .dataset-work/audit/release-validation.json
```

The checked-in reference includes output and split checksums. The full
dataset rebuild requires the saved raw inputs or the checksum-checked
fetch step in the [dataset instructions](../data-processing/README.md).
Live public verification uses `CODEPULSE_TEST_GITHUB_LIVE=1` with the
GitHub integration test and depends on upstream availability and quota.

## Files modified

- Runtime and dependencies — `backend/main.py`, `backend/__main__.py`,
  removed `backend/db.py`, `backend/requirements.in`,
  `backend/requirements.txt`, `testing/requirements.txt`.
- Evidence collection and analysis — `backend/github/client.py`,
  `backend/github/store.py`, `backend/regression/routes.py`,
  `backend/analysis/dependencies.py`.
- Access controls — `backend/api/routes.py`, `backend/auth/organizations.py`,
  `backend/database/models.py`,
  `backend/migrations/versions/0007_notification_recipient_scope.py`.
- Evidence and verification — `machine-learning/ci-evaluation.json`,
  `testing/test_audit_contract.py`, `testing/test_auth_integration.py`,
  `testing/test_database_integration.py`, `testing/test_dependency_graph.py`,
  `testing/test_github_integration.py`, `testing/test_health.py`,
  `frontend/e2e/workspace.spec.ts`, and this report.
