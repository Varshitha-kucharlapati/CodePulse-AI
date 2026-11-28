# System architecture

CodePulse is a React workspace backed by a FastAPI service and a separate durable job worker. The application stores repository, account, and prediction records in PostgreSQL and uses MLflow to track candidate training.

| Directory           | Responsibility                                                                                                          |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `frontend/`         | React workspace, auth state, navigation, charts and Playwright tests                                                    |
| `backend/`          | FastAPI routes, tenant-aware repositories and services, GitHub integration, analysis, prediction, migrations and worker |
| `data-processing/`  | Source acquisition, validation, labels, preprocessing, provenance and frozen benchmark inputs                           |
| `machine-learning/` | Training configuration, evaluation artifacts and optional embedding research                                            |
| `testing/`          | Backend, database, ML, security and workflow tests                                                                      |
| `infrastructure/`   | Application images, Nginx, Caddy, PostgreSQL settings and verification utilities                                        |

## Request and job boundaries

1. Nginx serves the Vite build and proxies relative `/api/` URLs to FastAPI. Vite uses the same API paths in host development. In production, Caddy terminates TLS before requests reach Nginx. The database, worker and MLflow stay on the Compose network.
2. FastAPI validates inputs and verifies identity and role membership before entering a tenant-scoped transaction. PostgreSQL row-level security and composite foreign keys enforce the organization and repository boundaries. Private resource lookups are scoped before returning data.
3. The API queues repository synchronization and model training in PostgreSQL. A worker claims jobs with database locks and writes completion or a safe failure status. Webhooks use signature verification and a deduplicated delivery inbox. GitHub data can be partial because of permissions, provider limits or expired artifacts.
4. The GitHub metadata importer and the source object reader have separate inputs. The reader accepts administrator-configured, read-only Git stores and reads commit trees and blobs without checking out code. Python AST and Radon produce structured changes, and NetworkX traverses identified dependency edges to estimate impact.
5. CI inference builds point-in-time features, validates the requested model bundle, scores and explains the exact SHA, and persists the feature snapshot, model reference, prediction and explanation. Regression selection uses static impact and available per-test evidence independently of the CI score. Release risk uses both kinds of evidence for an advisory report.
6. The worker records candidate artifacts and run metadata in MLflow. The API uses the verified shared bundle and an organization-scoped deployment record. Administrator approval and evaluation gates control activation. PostgreSQL stores live prediction telemetry and joins eligible verified outcomes to calculate observed performance.

## Runtime and persistence

| Surface                           | Operational behavior                                                 |
| --------------------------------- | -------------------------------------------------------------------- |
| `GET /api/v1/health/live`         | API liveness independent of PostgreSQL                               |
| `GET /api/v1/health/ready`        | PostgreSQL connection and UTF-8 readiness, with 503 when unavailable |
| Migration container               | Applies Alembic changes before the API and worker start              |
| Worker heartbeat                  | Reports a recent queue poll                                          |
| PostgreSQL, MLflow, job artifacts | Separate named volumes survive routine Compose shutdown              |
| Production edge                   | Public HTTPS entry point with persistent certificate data            |

Structured request logs include request IDs, status and elapsed time. Persistent state, credentials and privileges differ between development and production. [API contract](api-v1.md) · [Database and isolation](database.md) · [Deployment and recovery](deployment.md) · [Security design](security-review.md)
