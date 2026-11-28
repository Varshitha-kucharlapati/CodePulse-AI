# CodePulse AI

**Understand what changed, forecast CI build risk, and choose regression tests within a time budget.**

A developer reviewing a change often has to piece together its blast radius, recent CI failures, and which tests to run from several tools. CodePulse connects that evidence to the commit under review. It combines GitHub history, Python static analysis, and an experimental CI risk score in one workspace, with a record of the evidence behind each recommendation.

The main innovation is the **budget-aware regression test planner**. It reserves mandatory tests first, then ranks optional tests by marginal value per estimated millisecond. It accounts for dependency impact, observed test history, module criticality, and overlapping coverage. When evidence is sparse or critical paths remain uncovered, it recommends a wider run. The output is advisory and uses estimated serial time.

## Application screenshots

Captured from the running Docker application. The workspace shows a newly created local organization. The commit history shows four commits imported live from `actions/hello-world-javascript-action`. GitHub rate limits made that import partial. The model screen shows validation metrics from the served artifact. The held-out results are reported separately below.

| Landing page                                                                    | Developer workspace                                                                           |
| ------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| ![CodePulse landing page with product navigation](docs/screenshots/landing.png) | ![CodePulse dashboard for a newly created local organization](docs/screenshots/workspace.png) |

| Live GitHub commit history                                                                                        | Model validation and calibration                                                                                             |
| ----------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| ![Commit history with four records imported from a public GitHub repository](docs/screenshots/commit-history.png) | ![Model performance screen showing the deployed artifact and validation calibration](docs/screenshots/model-performance.png) |

## Features

- **GitHub repository intelligence.** Connect public repositories, browse commits and pull requests, and import workflow attempts and available test artifacts. Private access and push or pull request automation require an authorized GitHub App. Synchronization reports unavailable history and artifacts. Check runs summarize advisory findings, and pull request comments require an explicit allowlist.
- **Python change and dependency analysis.** Compare commits using Git, AST and Radon. Review churn, complexity, changed functions, imports, exception handling and test changes. Explore dependency cycles, likely downstream impact and related tests.
- **CI forecasts and explanations.** Score eligible commits with the served trained model, view its version and timestamp, and inspect signed TreeSHAP attributions and prior CI evidence. Release assessment and failure diagnosis surface evidence and possible causes for human review.
- **Model operations.** Track runs and candidate artifacts in MLflow. The organization workspace separates prediction telemetry from performance joined to verified outcomes. Model promotion and rollback require administrator review and an audit record.
- **Organization workspace.** Role-based access, repository isolation, audit logs, notifications, and a responsive light and dark interface.

## Quick start

Use Docker Desktop with Linux containers on Windows 11 or Docker Engine on Linux. Use Compose v2.24.4 or later. From this repository's root in PowerShell, run:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:5173/api/v1/health/ready
```

On Linux, copy `.env.example` to `.env` if it does not exist, run the same Compose command and use `curl --fail http://localhost:5173/api/v1/health/ready`. Open [CodePulse](http://localhost:5173), register a local account, and create an organization. Follow the [demonstration script](docs/demo-script.md) for the repository and model workflows. [Windows and Linux setup](docs/setup.md)

| Setting                                                        | When to configure it                                                                                                            |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`, `MLFLOW_PORT`         | Defaults are loopback ports 5173, 8000, 55432, and 5000. Change them on conflicts.                                              |
| `AUTH_PUBLIC_ORIGIN`                                           | Match the exact browser origin. Use HTTPS for production.                                                                       |
| `POSTGRES_*`                                                   | Local defaults are for development. Set production credentials via the secret files in `.env.production.example`.               |
| `GITHUB_OAUTH_*`, `GITHUB_APP_*`, `GITHUB_WEBHOOK_SECRET`      | Optional server-side settings for OAuth, authorized private access, and webhooks.                                               |
| `CODEPULSE_ANALYSIS_REPOSITORIES`                              | Map organization and repository IDs to an operator-provisioned Git object store. Mount it read-only for Docker source analysis. |
| `CODEPULSE_MODEL_DIRECTORY`, `CODEPULSE_MODEL_METADATA_SHA256` | Optional operator-selected default model bundle and independently verified metadata checksum.                                   |

See [.env.example](.env.example), [.env.production.example](.env.production.example), [source analysis setup](docs/source-analysis.md), and the [GitHub App guide](docs/github-automation.md).

## Architecture and stack

```mermaid
flowchart LR
  Browser[React workspace] --> Web[Nginx / same-origin API proxy]
  Web --> API[FastAPI v1]
  GitHub[GitHub REST API and webhooks] <--> API
  API --> DB[(PostgreSQL)]
  Worker[Background worker] <--> DB
  Worker <--> GitHub
  Worker --> MLflow[Private MLflow server]
  Worker --> Artifacts[(Candidate artifact volume)]
  Artifacts --> API
  Git[Read-only Git objects] --> API
  Git --> Worker
```

The frontend uses React, TypeScript, Vite, Tailwind CSS, Radix UI primitives, and Recharts. The backend uses FastAPI, Pydantic, SQLAlchemy and Alembic. Python AST, Radon and NetworkX power source analysis. Scikit-learn and XGBoost power the structured ML experiments, with MLflow for tracking. pytest, Vitest and Playwright cover the main paths. Docker Compose runs the local stack. Caddy terminates HTTPS in the production overlay. [System architecture](docs/architecture.md)

PostgreSQL models users, memberships and GitHub installations, then scopes repositories, branches, commits, pull requests, source files and changes to their organization. CI builds link run attempts to commits and test executions. A prediction binds an exact commit SHA, immutable feature snapshot and model version. Explanations, audit logs, jobs and notification records are persisted. Scoped transactions, composite foreign keys and row-level security enforce tenant boundaries. [Database schema](docs/database.md)

## Datasets and feature engineering

The frozen reference release contains **3,077 CI observations**, **130 defect records** from 65 date-verified buggy/fixed pairs, and **10 timed test observations**. The three tasks have separate labels and evaluation protocols. Only the **GitHub Actions** cohort contributes rows to the released CI model.

| Source                                     | Use and terms                                                                                                                                                                                                                                                                                  |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TravisTorrent, Beller, Gousios and Zaidman | 800 historical CI observations after verification and filtering. Publisher lists CC BY 4.0. [Versioned archive](https://figshare.com/articles/dataset/TravisTorrent/19314170/1)                                                                                                                |
| GitHub Actions dataset, Sanusi and Faruna  | 2,275 archived workflow attempts across four public repositories after verification and filtering. Publisher lists CC BY 4.0 for the dataset. [Versioned dataset](https://data.mendeley.com/datasets/mggwn7rj9f/1)                                                                             |
| BugsInPy                                   | Benchmark case metadata and verified Git timestamps. No top-level license was found in the pinned tree. Consult upstream terms and each subject project's license before redistribution. [Pinned benchmark](https://github.com/soarsmu/BugsInPy/tree/11c5f1eea954a42132cfd06bf257766a7963e0fd) |
| Controlled CodePulse pytest                | Two captured runs and ten timed observations from one commit. The checked-in manifests contain provenance and checksums. [Reference receipts](data-processing/reference-inputs/controlled/)                                                                                                    |

The shared schema supports churn, complexity and dependency changes, test and coverage history, repository age and prior CI evidence. The shipped estimator uses **only the two inputs validated for the published cohort**, the count of verified prior outcomes and their failure rate in the 30 days before prediction. Exclude all runs of the current SHA, current-build results and durations, and outcomes available at or after prediction time. Group repeated commits across splits and fit preprocessing and weighting on training data only. [Feature definitions](docs/features.md) · [Data dictionary](docs/data-dictionary.md) · [Dataset rebuild](data-processing/README.md)

## Measured CI model results

The experiments use chronological holdouts and repository-disjoint splits. Validation is ordered into tuning, calibration and selection. Both selections and thresholds were frozen before test scoring. The cross-repository holdout is **warm-start**. Training and validation exclude the test repository, but inference may use its already-available build history. PR-AUC below is average precision, and smaller Brier scores are better.

| Candidate                                           | Future CI PR-AUC | Future CI Brier | Unseen repo PR-AUC | Unseen repo Brier |
| --------------------------------------------------- | ---------------: | --------------: | -----------------: | ----------------: |
| Majority / constant                                 |           0.1441 |          0.1269 |             0.1250 |            0.1115 |
| Historical failure rate                             |           0.2040 |          0.1299 |         **0.1882** |        **0.1096** |
| Logistic regression                                 |           0.1441 |          0.1359 |             0.1168 |            0.1125 |
| Decision tree, selected on chronological validation |           0.1399 |          0.1346 |             0.1250 |            0.1238 |
| Random forest                                       |           0.1635 |          0.1346 |             0.1322 |            0.1162 |
| XGBoost, selected on cross-repository validation    |           0.1521 |          0.1398 |             0.1188 |            0.1180 |

The future test scored 354 attempts with 51 failures and abstained on 39. Its selected tree had precision 0.1441, recall 1.0000 and F1 0.2519. The bundled cross-repository XGBoost artifact scored 80 attempts with 10 failures. It detected **0 of 10** at the frozen threshold, with six false alarms, ROC-AUC 0.4114 and warmed p95 inference of 0.629 ms on the evaluation host. The historical baseline ranked better on both test sets. The shipped model is experimental and fails the current promotion criteria. Use ordinary CI and human review. The [model card](docs/model-card.md) and [full evaluation](machine-learning/ci-evaluation.md) include calibration, confusion matrices and latency methodology.

Frozen CodeBERTa embeddings also failed the benefit criteria. On the matched cross-repository sample, fusion achieved 0.1080 PR-AUC versus 0.1511 for matched XGBoost. Warmed p95 was 82.568 ms versus 0.320 ms. The experimental encoder stays out of the application serving path. [Embedding experiment](machine-learning/deep-evaluation.md)

## Regression optimizer findings

The reference test data contains zero failures, so the current optimizer reports a deterministic heuristic and leaves test failure probabilities null. It reserves mandatory tests, estimates duration from prior executions or a fallback and discounts duplicate coverage. It returns an explicit infeasibility error when mandatory estimated cost exceeds the budget.

| Method in the controlled replay | Failures detected | Mean test time | Critical-module coverage |
| ------------------------------- | ----------------: | -------------: | -----------------------: |
| Run all tests                   |              100% |         287 ms |                     100% |
| Budget optimizer                |               40% |          58 ms |                     100% |
| Random selection, 20 seeds      |               40% |        65.0 ms |                      70% |
| Shortest test first             |               40% |          58 ms |                     100% |
| Historical failure frequency    |               40% |          58 ms |                     100% |
| Dependency only                 |               60% |        61.7 ms |                   83.33% |

The three controlled changes produced five measured pytest failures. A separate historical replay selected tests estimated at 3,000 ms that actually took 6,273 ms. Both historical runs passed, so they could not measure detection. The controlled experiment supports neither a general failure-detection improvement nor a wall-clock savings claim. [Experiment protocol and reproducer](docs/regression-selection.md)

## API, testing, and deployment

- **API.** Use `/api/v1` and bearer authentication for protected resources. Interactive docs are at [Swagger UI](http://localhost:8000/api/v1/docs) and the schema is at [OpenAPI JSON](http://localhost:8000/api/v1/openapi.json). [API examples](docs/api-v1.md)
- **Tests.** Set up the pinned Python test environment and Docker PostgreSQL before running integration tests. Run `python -m pytest -q`, `npm run lint`, `npm run test:components -w frontend`, and `npm run build`. Use Playwright against the running stack. Set `CODEPULSE_TEST_POSTGRES=1` for the database suite. [Developer workflow](CONTRIBUTING.md) · [Verified deployment results](docs/deployment.md#verification-on-windows-11)
- **Reproduce.** The [model card](docs/model-card.md#reproduce) shows how to train into fresh directories. The [data processing guide](data-processing/README.md) documents the checksum-verified dataset build. Run `python -m backend.regression.evaluation --output .dataset-work/regression-evaluation.json` after creating `.dataset-work`.
- **Deploy.** Use the [cloud deployment guide](docs/deployment.md) for pinned images, a single Linux VM, HTTPS, migrations, backups and rollback. The production topology was tested locally. Public DNS, public certificates, and the hosted release workflow still need verification on an authorized target.

## Security and known limitations

Organization roles and PostgreSQL RLS protect tenant data. The application uses hashed passwords, rotated refresh credentials, signed webhook verification, and server-side GitHub credentials. Source analysis reads Git objects without importing or executing repository code. The optional pytest runner uses a restricted, disposable Docker sandbox. Review the [security design and assumptions](docs/security-review.md) before accepting untrusted workloads.

Static analysis focuses on Python and can miss dynamic calls, imports and generated tests. GitHub rate limits, expired artifacts and missing Git objects can leave gaps. The current release uses limited build history from four public repositories. The defect dataset supports research and does not supply a deployed defect predictor. Timing estimates do not include all CI setup, parallel scheduling or contention.

Future work prioritizes prospective evaluation across more repositories, reliable per-test failure and coverage history, calibrated budget estimates, and broader static-language support. A candidate should only replace the default after meeting measured promotion criteria.

## License and acknowledgments

This checkout contains no project-level license file. The copyright holder needs to select and publish a license before the source can be described as openly licensed. Dataset, pretrained model and dependency terms apply independently. Public availability of a GitHub repository does not by itself grant redistribution rights.

Thanks to the TravisTorrent, GitHub Actions dataset, BugsInPy and CodeBERTa authors and to the maintainers of the project's dependencies. The release uses filtered or derived dataset records; the [reference manifest](data-processing/reference/manifest.json) records the input snapshots and checksums. [Third-party and data notices](docs/third-party.md)

## Evaluate or contribute

[Final readiness audit](docs/final-readiness-audit.md) · [Demo walkthrough](docs/demo-script.md) · [Résumé project entry](docs/resume.md) · [Technical interview Q&A](docs/interview-preparation.md) · [Contributor guide](CONTRIBUTING.md)
