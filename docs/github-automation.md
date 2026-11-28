# GitHub App automation

CodePulse analyses signed branch pushes and same-repository pull requests when they are opened, reopened, updated, or marked ready for review. The webhook returns HTTP 202 after validating the delivery and writing eligible events to PostgreSQL. The worker analyses the exact base and head revisions, records its findings, and publishes a completed neutral check run for the head SHA. The check links to a report that requires CodePulse sign-in and organization membership.

## Configure an authorized test installation

1. Register or use an existing GitHub App and install it on **Only select repositories**, choosing the test repository. Set the webhook URL to `https://<codepulse-host>/api/v1/github/webhook`, configure a unique high-entropy webhook secret, and subscribe to **Push** and **Pull request** events.
2. Grant repository **Contents: read**, **Actions: read**, **Pull requests: read**, and **Checks: write**, along with the default **Metadata: read**. If the repository owner explicitly authorizes comments, grant **Pull requests: write** and add that repository's numeric GitHub ID to the comment allowlist. The worker scopes each short-lived token to that repository and requests separate read, check-write, and optional comment-write permissions.
3. Set the following values in the backend deployment. Mount the private key as a read-only secret readable by the API and worker. With Compose, mount the same host secret into both services using a local override, such as at `/run/secrets/github-app.pem`, and use the container path below. Set `AUTH_PUBLIC_ORIGIN` to the public HTTPS web origin as well so sign-in works through GitHub report links.

| Setting                                 | Value                                                                                                                                            |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GITHUB_APP_ID`                         | GitHub App ID                                                                                                                                    |
| `GITHUB_APP_PRIVATE_KEY_FILE`           | Mounted private key path                                                                                                                         |
| `GITHUB_APP_INSTALLATIONS`              | JSON mapping of CodePulse organization UUIDs to allowed GitHub installation IDs, for example `{"11111111-1111-1111-1111-111111111111":[123456]}` |
| `GITHUB_WEBHOOK_SECRET`                 | Matches the secret in the App's webhook settings                                                                                                 |
| `CODEPULSE_PUBLIC_URL`                  | HTTPS origin used for report links                                                                                                               |
| `CODEPULSE_GITHUB_COMMENT_REPOSITORIES` | Optional comma-separated numeric repository IDs, empty by default                                                                                |
| `CODEPULSE_GITHUB_TEST_BUDGET_MS`       | Estimated execution-time budget, default 60000 ms                                                                                                |

Run `docker compose up -d --build --wait` to apply the migration and start the API, worker, and web service. In CodePulse, connect the repository to the intended organization using the authorized installation ID. If the same installation and repository are mapped to multiple organizations, incoming events are ignored until the binding is unambiguous. For an existing read-only connection, see [how to connect through an installation](github.md#private-repositories-and-authenticated-artifacts).

For a PostgreSQL deployment with dedicated service logins, the migration creates the `codepulse_automation` NOLOGIN role. Grant API and worker logins the ability to assume that role for webhook ingestion and processing. Existing scoped application writes still use `codepulse_runtime`.

[GitHub webhook signature validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries) · [GitHub check-run API](https://docs.github.com/en/rest/checks/runs)

## Reports and limits

- The worker reads Git objects without checking out or executing source. The report shows static code differences, dependency impact, and regression recommendations under the estimated time budget. Test durations may be estimated. A recommendation does not run tests.
- The existing experimental CI model and its explainability pipeline use eligible, verified, completed GitHub Actions outcomes from the 30 days before webhook receipt. The input excludes the analyzed SHA and post-receipt outcomes. The worker uses run-attempt metadata currently available from GitHub and cannot reconstruct superseded historical attempts. If history is inaccessible, capped, or insufficient, or if the model artifact is unavailable, the report explicitly marks the prediction unavailable or insufficient.
- Fork pull requests, tag pushes and branch deletions are ignored. A new branch push with no previous SHA can generate a prediction, with the comparison and test recommendation gap shown in the report.
- The delivery list shows the latest 25 events. Check runs are advisory and use `neutral`. Keep this check out of required branch protection and deployment rules if it should remain advisory. CodePulse does not change those rules.
- Temporary failures are retried up to four total attempts and respect GitHub's retry delay. A check or comment write with an ambiguous response is reconciled by looking for this App's existing publication. If GitHub cannot confirm the write, the report marks publication unconfirmed rather than repeating the write. An interrupted worker that already saved its analysis resumes publication.

## Verify with an authorized test repository

Use an existing eligible delivery from the App's **Recent deliveries** and select **Redeliver**, or have an authorized repository owner generate a test-branch push and a same-repository pull request. Verify that:

1. GitHub shows HTTP 202 for both deliveries. CodePulse **GitHub automation** shows the same head SHAs and pull request number.
2. The analysis report lists the changed modules and available evidence. Where CI history exists, inspect the persisted model version and contribution details. Confirm the estimated test runtime stays within the configured budget.
3. GitHub shows one neutral check per processed event. Its **Details** link opens the corresponding protected report after login. A comment appears only for an authorized, allowlisted pull request. Redeliver the same event and confirm the report and publications are not duplicated.

For a local verification against the controlled GitHub HTTP fixture, start PostgreSQL and run `CODEPULSE_TEST_POSTGRES=1 python -m pytest -q testing/test_github_automation.py` on Linux. On Windows PowerShell, use `$env:CODEPULSE_TEST_POSTGRES='1'` followed by `.venv/Scripts/python -m pytest -q testing/test_github_automation.py`. This exercises the actual migration, worker, Git analysis, model artifact, explanations, and report persistence.
