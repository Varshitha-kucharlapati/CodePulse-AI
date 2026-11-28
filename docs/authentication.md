# Authentication and authorization

Open `/register` to create an account, `/login` to sign in, and `/profile` to update your display name or change a local password. The Organizations page lists memberships and repositories. An administrator adds or updates a member using the Account ID shown in that person's profile. Share the ID through a trusted channel. Local registration does not verify ownership of the email used as a login identifier.

A user can create an organization and becomes its first administrator. Roles apply per organization. Each private repository request checks active membership, then uses a transaction with PostgreSQL row-level security. Revoking a membership takes effect on subsequent requests without waiting for an access token to expire.

| Role                | Repositories | Test executions | Risk predictions | Auth audit events | Manage members |
| ------------------- | ------------ | --------------- | ---------------- | ----------------- | -------------- |
| Developer           | Yes          |                 | Yes              |                   |                |
| QA engineer         | Yes          | Yes             |                  |                   |                |
| Engineering manager | Yes          | Yes             | Yes              | Yes               |                |
| Administrator       | Yes          | Yes             | Yes              | Yes               | Yes            |

Existing owner and admin memberships map to Administrator. Existing member maps to Developer. Legacy viewers retain repository read access. The API prevents removal or demotion of an organization's last administrator.

## Sessions

Passwords are hashed with Argon2id. Access tokens expire after 10 minutes and are kept in browser memory. The refresh cookie is HttpOnly, SameSite=Strict, and marked Secure on HTTPS. Refresh tokens rotate on use, have a seven-day lifetime, and belong to a session with a 30-day absolute limit. The database stores only token digests. Presentation of a used refresh token revokes the session. Logout revokes the current session, and a password change revokes every session for the account.

Registration, login, refresh, and logout verify the configured browser Origin. Authentication and membership throttles use shared PostgreSQL counters. A limited response includes `Retry-After`. Set `AUTH_PUBLIC_ORIGIN` to the exact public origin, including the port if applicable. HTTP is supported for loopback development. Use HTTPS for deployed installations. If deploying behind a proxy, set `AUTH_TRUSTED_PROXIES` to only the trusted proxy addresses or CIDRs and ensure those proxies overwrite inbound forwarding headers. Without trusted forwarding, clients behind a proxy share its IP rate limit.

A trusted server process uses `codepulse_auth` for credentials, sessions, and authorization metadata, and switches to `codepulse_runtime` for tenant data. In production, the application database login should be allowed to set both roles, with no superuser, object ownership, or RLS bypass privileges. Migration credentials are separate. Local Compose uses the development database administrator as the connecting role and switches to the restricted roles inside transactions. Run `python -m backend.auth.maintenance` periodically under an administrative maintenance account to prune expired session and rate-limit data. Auth events are retained for audit. The schema downgrade refuses to remove the revocation column while revoked memberships exist.

## GitHub OAuth

Create a GitHub OAuth app using your frontend origin and this callback URL:

```text
<AUTH_PUBLIC_ORIGIN>/api/auth/github/callback
```

Set `GITHUB_OAUTH_CLIENT_ID` and `GITHUB_OAUTH_CLIENT_SECRET` in the backend environment and recreate or restart the API. CodePulse uses the authorization-code flow with PKCE S256 and a short-lived, browser-bound, single-use state. It reads the verified primary email, identifies returning users by GitHub account ID, and does not store the GitHub access token. An email collision with an existing CodePulse account prevents automatic linking. [GitHub OAuth app setup](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app) · [GitHub authorization flow](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)

## Verification

Run the PostgreSQL integration suite described in [Database integration tests](database.md#integration-tests). The suite mocks GitHub's HTTP responses and verifies browser-state binding, token exchange parameters, replay rejection, and email collision handling.

For browser tests, run a disposable Compose stack because the tests create users and organizations. From the repository root, install dependencies with `npm ci`, install Chromium with `npm exec -w frontend -- playwright install chromium`, then run `npm run test:e2e -w frontend`. Set `CODEPULSE_BROWSER_URL` if the stack uses a different origin. On Windows with Microsoft Edge installed, set `PLAYWRIGHT_CHANNEL=msedge` to run against it without downloading Chromium.
