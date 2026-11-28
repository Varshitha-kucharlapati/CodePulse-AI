# CodePulse API v1

With the Compose stack running, open Swagger UI at
`http://localhost:8000/api/v1/docs` or retrieve the OpenAPI document at
`/api/v1/openapi.json`. ReDoc is available at `/api/v1/redoc`.
Both viewers also work through the app origin. They use version-pinned assets
with integrity checks, so interactive rendering needs browser access to the CDN.
The JSON document is available directly from CodePulse.
Existing `/api` routes remain available to older clients. New integrations
should use `/api/v1`. The GitHub OAuth provider callback remains at the
registered legacy URL.

Authenticate with a bearer access token issued by the auth endpoints.
Browser refresh and logout use credential cookies restricted to auth paths.
Organization membership and role checks apply to tenant resources.
Errors on the versioned API include `error.code`, `error.message`,
`error.request_id`, and field locations when applicable. Responses expose
`X-Request-ID` for correlation with server logs.

## Resources

Paths below are relative to `/api/v1`. In repository paths, prefix the suffix
with `/organizations/{organization_id}/repositories/{repository_id}`.

| Resource                  | Operations                                                                                                      |
| ------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Accounts                  | Register, log in, refresh, log out, start GitHub OAuth, view or edit `/users/me`                                |
| Organizations             | List and create organizations, list and administer members, read audit events                                   |
| Repositories              | List and read repositories, connect GitHub repositories, queue synchronization                                  |
| Commits and CI            | List and read `/commits` and `/builds`, list a build's `/tests`                                                 |
| Static analysis           | Create or retrieve `/analysis`, build an `/analysis/dependency-graph`                                           |
| CI predictions            | Score `/predictions/ci-failure`, list saved `/predictions`, read a specific prediction's `/explanations`        |
| Regression test selection | Send budget and commit range to `/test-recommendations`                                                         |
| Releases                  | Compare current and previous commits with `/release-risk`                                                       |
| Notifications             | List your own notifications and mark them read                                                                  |
| Model management          | List the organization model registry, read active model metadata, queue a candidate training and evaluation job |

Paginated resource responses return `items` and `next_cursor`. Pass that
cursor as `after` and specify a `limit` from 1 to 100. Organization, membership,
and repository lists keep their array shape and expose their next cursor in
`X-Next-Cursor`. Commit and build inventories are imported records. An empty
page can reflect an incomplete import.

A successful CI prediction saves its model reference, immutable feature
snapshot, probability, explanation, and audit event in one database
transaction. Insufficient data returns 422, and an unavailable model
returns 503. The test-selection endpoint runs the implemented deterministic
heuristic and reports null test-level probabilities when a validated
test-level model is unavailable.

## Background work

Repository synchronization and candidate model training return 202 with a
job ID and a `Location` pointing to
`/api/v1/organizations/{organization_id}/jobs/{job_id}`.
Poll that location until the status is `succeeded` or `failed`. The
response contains the actual service result or a safe error code. Completion
notifications are sent to the submitting member when the notification write
succeeds. The job status remains the authoritative result.

An active sync is unique per organization and repository. An active CI
training job is unique per organization. A duplicate submission reuses the
original job and its parameters. PostgreSQL row and advisory locks coordinate
workers. An interrupted job is marked failed when a worker detects that its
claim was lost. An operator can submit a fresh job after reviewing the result.
The legacy synchronous sync endpoint shares the repository execution lock.

Compose starts a separate worker from the API image, which includes the
reference dataset and training configuration. Candidate models and reports go to the
worker artifact volume and candidate metadata is recorded in the organization
registry. The active model is selected by the operator's deployed artifact
configuration. Candidate training uses the existing reproducible training
and holdout evaluation workflow. On a host without Compose, run
`python -m backend.jobs.worker` from the repository root after migrations.
Optional worker settings are `CODEPULSE_JOB_DATASET`,
`CODEPULSE_JOB_TRAINING_CONFIG`, and `CODEPULSE_JOB_ARTIFACTS`.
A restricted worker database login needs permission to assume
`codepulse_job_worker` for queue access and `codepulse_runtime` for
authorized, tenant-scoped processing.

## Try the API locally

Run the [development stack](setup.md). This example uses Bash, curl and jq, and creates a disposable local account and organization. Use a unique email and slug on each run. The token stays in the shell variable.

```bash
set -euo pipefail
origin=http://localhost:5173
api="$origin/api/v1"
suffix="$(date +%s)"
curl -fsS "$api/health/ready"

token="$(curl -fsS "$api/auth/register" \
  -H "Origin: $origin" \
  -H 'Content-Type: application/json' \
  --data "$(jq -n --arg email "docs-${suffix}@example.com" \
    '{email:$email, display_name:"Docs reviewer", password:"Disposable local review session"}')" \
  | jq -er .access_token)"
auth=(-H "Authorization: Bearer $token")

org="$(curl -fsS "$api/organizations" "${auth[@]}" \
  -H 'Content-Type: application/json' \
  --data "$(jq -n --arg slug "docs-${suffix}" '{slug:$slug, name:"Docs Review"}')" \
  | jq -er .id)"
curl -fsS "$api/organizations/$org/repositories" "${auth[@]}"
```

Connect a public repository and queue an import to exercise the GitHub REST API. Public requests can hit GitHub's anonymous rate limit. The status and result report failures or partial data from the live import.

```bash
repo="$(curl -fsS "$api/organizations/$org/github/repositories" "${auth[@]}" \
  -H 'Content-Type: application/json' \
  --data '{"owner":"actions","name":"hello-world-javascript-action"}' | jq -er .id)"
job="$(curl -fsS "$api/organizations/$org/github/repositories/$repo/sync" "${auth[@]}" \
  -H 'Content-Type: application/json' --data '{}' | jq -er .id)"
curl -fsS "$api/organizations/$org/jobs/$job" "${auth[@]}"
```

Poll the last URL using the submitted job's `Retry-After` value. Once a sync succeeds, list imported commits with `GET /organizations/{organization_id}/repositories/{repository_id}/commits?limit=20`.

For the following operations, use the organization and repository prefix from the resource table and full imported SHA values. Copy the exact field names into the corresponding Swagger request body.

| POST suffix                  | JSON body fields                    | Successful result                                           |
| ---------------------------- | ----------------------------------- | ----------------------------------------------------------- |
| `/analysis`                  | `base_sha`, `head_sha`              | Stored source comparison                                    |
| `/analysis/dependency-graph` | `base_sha`, `head_sha`              | Static graph and change impact                              |
| `/test-recommendations`      | `base_sha`, `head_sha`, `budget_ms` | Ranked tests, estimated cost and fallback evidence          |
| `/predictions/ci-failure`    | `commit_sha`                        | Probability, model version, prediction time and explanation |
| `/release-risk`              | `current_sha`, `previous_sha`       | Release comparison and evidence gaps                        |

Analysis and test recommendation need Git objects provisioned on the backend. A forecast can return 422 when sufficient history is missing. A job can succeed with a partial import result. Preserve those states in API clients and surface the request ID for troubleshooting. [Source configuration](source-analysis.md) · [Optimizer inputs](regression-selection.md) · [Release evidence](release-risk.md)
