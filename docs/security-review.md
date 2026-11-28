# CodePulse application security review

## Controls reviewed

| Area                          | Control                                                                                                                                                                                                                                                                                                                                               |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Passwords and sessions        | Argon2id hashes, equal-cost password verification for unknown accounts, bounded hashing concurrency, short-lived hashed access tokens, rotating refresh tokens, revocation on replay and password change, and logout revocation with a valid access token when the refresh cookie is absent or invalid.                                               |
| Tenant boundaries             | Authentication and role checks at the API, tenant-scoped PostgreSQL transactions, row-level policies, and composite organization and repository foreign keys. Model approvals and pull request publications require scoped authorization.                                                                                                             |
| Browser security              | Same-origin API by default with no CORS grants. Cookie-authenticated writes check the exact Origin. Refresh cookies are HttpOnly and SameSite Strict. HTTPS enables Secure cookies. GitHub OAuth verifies state, browser binding and PKCE. React renders imported text as data. Nginx enforces a script CSP and framing restrictions.                 |
| Abuse resistance              | Shared PostgreSQL limits for authentication and expensive application routes, edge API throttling, vetted proxy addresses, bounded bodies even when streamed, webhook HMAC verification before parsing with duplicate-delivery protection, bounded archive entries, and timeouts on upstream calls.                                                   |
| Credentials and audit         | GitHub OAuth and installation credentials stay on the backend. HTTPS calls reject unapproved redirects and Git children receive an allowlisted environment. Logs use route templates without payloads, paths supplied by clients, query strings, or tokens. Database audit events cover authentication, repository actions, and deployment approvals. |
| Injection and untrusted files | Parameterized SQLAlchemy statements, fixed Git commands with validated revisions, and no checkout or execution during repository analysis. GitHub JUnit ZIPs are read in memory with size limits and unsafe members rejected, and parsing uses hardened XML. BugsInPy metadata paths and sizes are bounded.                                           |
| Model artifacts               | External defaults require a trusted metadata SHA-256 separate from the bundle. Approved registry bundles are independently verified against their persisted metadata and reference checksums. Models use native XGBoost or restricted Skops, with size and symlink checks. Legacy pickle or Joblib bundles must be reproduced by retraining.          |

## Isolated pytest

Build the trusted image from the project root before using dataset capture or the controlled regression benchmark.

```sh
docker build -f infrastructure/test-sandbox.Dockerfile -t codepulse-test-sandbox:py312 .
```

The host passes a bounded tar of a committed Git tree through stdin to a disposable Linux container. The container rejects path escapes, symlinks and special files before extraction. The runner uses a non-root user, a read-only root filesystem, a size-limited tmpfs, no capabilities, no network, no host environment or bind mounts, and no Docker socket. CPU, RAM, processes, file descriptors, output and execution time are bounded. On a controller timeout it removes only the uniquely named test container. The built-in image includes pytest. Tests with external system dependencies require a separately reviewed image or controlled environment.

The offline controller uses a local Linux Docker daemon or the Docker Desktop Linux engine on Windows. It fails when Docker or the prebuilt image is unavailable. Set `CODEPULSE_TEST_SANDBOX=1` when running `python -m pytest -q testing/test_security_regressions.py` to verify runtime isolation. Repository sync, prediction and webhook workers never run imported test code. See the [Docker runtime controls](https://docs.docker.com/reference/cli/docker/container/run).

## Deployment requirements

- Set `CODEPULSE_ENV=production`, an HTTPS `AUTH_PUBLIC_ORIGIN`, and a deployment-supplied PostgreSQL password. Keep service endpoints and MLflow on private interfaces. Scope database login roles and GitHub installations to their required access.
- Keep the GitHub App key mounted read-only and inject OAuth and webhook secrets using the deployment secret store. Use a trusted deployment channel for model metadata checksums and mount model artifacts read-only for the API.
- Trust only the reverse proxy addresses that overwrite inbound forwarding headers. Place distributed throttling, TLS policy, and operational log retention at the deployment boundary. Nginx's default throttle keys on its immediate peer.

## Remaining limitations

- Docker isolation is a shared-kernel boundary. Use a dedicated runner or VM for code from high-risk sources. A repository's tests can fabricate their own JUnit records, so isolated execution receipts are not independent attestations.
- Git, compression, XML, and native model readers still process structured input. Keep the underlying OS and container images patched and restrict model artifacts to trusted builds. The MLflow UI is an operator surface and needs separate access control in shared deployments.
- Existing encrypted storage, log retention, backup handling, TLS termination and GitHub App configuration depend on deployment. A package audit does not replace an OS or image scan.
- Use operator-managed local Git checkouts. CodePulse controls Git configuration for fetched object stores, while mounted checkout metadata remains part of the operator trust boundary.

## Verification

- The PostgreSQL-backed suite passed 57 tests. The opt-in live GitHub and Docker sandbox tests were skipped. The sandbox command and failure behavior passed their local regressions. The Docker build attempt was blocked because the Linux engine was unavailable, so this review does not establish runtime container isolation or verify the deployed Nginx configuration.
- All 14 Playwright tests passed against the native development stack, including the imported-content rendering check. Frontend lint and the production build passed.
- The dependency scan identified vulnerabilities in the previous Transformers and pytest pins. Following updates, `npm audit` and `pip-audit --no-deps --disable-pip` reported no known findings in the scanned lockfiles and separate PyTorch pin. The CodeBERTa checkpoint produced an embedding with the updated CPU dependencies. Logistic regression, decision tree, and random forest bundles loaded through the restricted serializer.
- Re-run package checks against the tracked requirement files. See [Skops persistence guidance](https://skops.readthedocs.io/en/stable/persistence.html).
