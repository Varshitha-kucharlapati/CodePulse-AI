# GitHub repository integration

For signed push and pull request processing and advisory check runs, see the [GitHub App automation guide](github-automation.md).

Open an organization in CodePulse and enter `owner/repository` in the GitHub connection form. An administrator can connect repositories. Developers, engineering managers, and administrators can run a sync. Active members can view the repository and its sync summary. A connection records repository metadata immediately. **Sync GitHub** imports history and reports any gaps.

## What is imported

- Repository identity, visibility, description, language, default branch, and GitHub timestamps
- Current branches and their head commits, with deleted branches marked after a complete branch scan
- Reachable commits in the selected window, with authored and committed timestamps, changed paths, and available text patches
- Pull requests updated in the selected window, with their current GitHub state, base and head, changed files, and available patches
- GitHub Actions workflow runs and available rerun attempts, preserving the provider status and conclusion
- Test cases and executions from accessible, uploaded JUnit XML artifacts. A workflow conclusion alone supplies no test-case outcome.

GitHub can omit patches for binary or large changes. CodePulse records omitted and locally truncated patches and flags provider file caps. The report also identifies inaccessible commits or attempts, expired archives, unsupported reports, ambiguous artifact-to-attempt attribution, and bounds reached during a sync. Workflow outcomes are still stored when their associated commit can no longer be fetched. Previously imported data is retained when a remote record disappears.

A new incremental connection starts with 30 days of history. Subsequent runs resume from dataset-specific watermarks with overlap and skip unchanged branch heads after a complete commit scan. Workflow discovery uses creation ranges, refreshes known unfinished runs, and rechecks a seven-day overlap. Use an explicit backfill to discover older reruns or test artifacts outside that overlap. An explicit historical window imports current API representations of records selected by their dates. It cannot reconstruct a former branch or pull request state.

Sync uses GitHub pagination, splits large workflow date ranges, and stores data under stable keys. ETag entries are bounded in memory and scoped by organization, repository, and access mode. Transient GET failures receive bounded retries. Rate limits return or record a retry delay and stop upstream calls for that sync. The per-run request and content limits keep work bounded. If a section is incomplete, rerun it or supply narrower historical windows through the API.

## Private repositories and authenticated artifacts

Use a GitHub App installed on only the repositories it should access. Give it read access to **Contents**, **Pull requests**, and **Actions**, plus the default **Metadata** permission. Set the following on the backend:

| Setting                       | Value                                                                                           |
| ----------------------------- | ----------------------------------------------------------------------------------------------- |
| `GITHUB_APP_ID`               | GitHub App ID                                                                                   |
| `GITHUB_APP_PRIVATE_KEY_FILE` | Path to the private key on the backend host or inside the API container                         |
| `GITHUB_APP_INSTALLATIONS`    | JSON object mapping CodePulse organization UUIDs to arrays of permitted GitHub installation IDs |

For example, `{"11111111-1111-1111-1111-111111111111":[123456]}` permits one installation in one CodePulse organization. Mount the key read-only as a deployment secret and ensure the API process can read it. A Compose override can mount a host secret at `/run/secrets/github-app.pem` and set the key path accordingly. Enter the authorized installation ID when connecting the repository. The API requests a short-lived, read-only installation token scoped to that repository. GitHub sign-in and repository access have separate permissions.

Public repository metadata and history work without credentials. GitHub may require authentication to download a public workflow's artifact. Connect that repository through an authorized GitHub App if artifact downloads need credentials. Artifact downloads use short-lived HTTPS redirects without forwarding GitHub authorization headers. [GitHub artifact API](https://docs.github.com/en/rest/actions/artifacts#download-an-artifact) · [GitHub App installation tokens](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app)

## API

All endpoints require a CodePulse bearer token and an active organization membership. Use the organization prefix `/api/organizations/{organization_id}/github`.

| Request                                   | Purpose                                                                                                      |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `POST /repositories`                      | Connect from `{"owner":"actions","name":"hello-world-javascript-action"}`, optionally with `installation_id` |
| `GET /repositories/{repository_id}`       | Read connection metadata and the most recent sync report                                                     |
| `POST /repositories/{repository_id}/sync` | Run incremental sync with `{}` or a backfill with timezone-aware `since` and optional `until`                |

For example, a historical payload can be `{"since":"2026-11-25T00:00:00Z","until":"2026-11-26T00:00:00Z","budget":52}`. The budget defaults to 48 HTTP requests and accepts 12 to 200. A saved partial sync returns its counts and issues. If GitHub sends rate-limit information, check `retry_after` or the `Retry-After` response header.

## Tests

The backend suite includes controlled tests for retry and pagination behavior, ETag revalidation, GitHub App token scope, artifact redirect safety, JUnit ingestion, and deduplication. To also compare database records against GitHub, set `CODEPULSE_TEST_POSTGRES=1` and `CODEPULSE_TEST_GITHUB_LIVE=1`, then run `python -m pytest -q -s testing/test_github_integration.py`. This opt-in check uses the public `actions/hello-world-javascript-action` repository and the provider's unauthenticated rate budget. Use the setup guide for the Windows Python command.
