# CodePulse AI deployment

## Release images

GitHub Actions runs backend lint, formatting, and PostgreSQL integration tests, frontend lint, component tests and type checking, and an image build and startup check with browser tests. The container job also exercises the isolated test sandbox and the production HTTPS topology.

After the default branch passes, an authorized maintainer can run **Publish release images** on that branch. It reruns CI before publishing the API and web images to GHCR. Record both digest references from the workflow summary. The VM reuses the API digest for migrations, the API process, and the worker. Keep the deployment configuration from the same commit as the images. Authenticate to GHCR with a read-only package credential if the images are private. [GitHub documentation on publishing Docker images](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images)

## Deploy to an authorized Linux VM

1. For a small deployment, start with one Linux amd64 VM with 2 vCPUs, 4 GiB RAM and a persistent SSD. Treat this as a sizing estimate. Check memory and disk usage during model training before adding concurrent workloads. Use a VM and storage you already have authorization to operate. This setup uses a PostgreSQL-backed job queue, webhook inbox, and rate limiter. MLflow uses its own local SQLite store and artifact volume.
2. Install Docker Engine, Compose v2.24.4 or later and OpenSSL. Keep Docker's data root on persistent storage. Limit SSH to trusted operators and allow inbound TCP 80 and 443. Point the service's public DNS A record to the VM. PostgreSQL, MLflow, the API and internal Nginx have no published host ports. The Compose production network uses `172.30.37.0/24`. Before first boot, check for address overlap with the host, VPNs and Docker networks.
3. On the VM, check out the release commit under `/opt/codepulse`, then prepare environment settings and distinct database passwords on the host.

```bash
cd /opt/codepulse
umask 077
cp -n .env.production.example .env.production
install -d -m 0700 .secrets
test -s .secrets/postgres_password || openssl rand -hex 32 > .secrets/postgres_password
test -s .secrets/runtime_password || openssl rand -hex 32 > .secrets/runtime_password
sudo chown root:1000 .secrets/postgres_password .secrets/runtime_password
sudo chmod 0440 .secrets/postgres_password .secrets/runtime_password
```

4. Set the release digests, DNS hostname, ACME contact, absolute secret paths and `AUTH_PUBLIC_ORIGIN` in `.env.production`. The public origin must include `https://` and match the URL used by browsers. Compose mounts passwords from files. The migrator uses the instance owner account and provisions a separate, restricted API and worker login. Changing the initial owner password file after PostgreSQL has initialized also requires rotating the PostgreSQL role password. Store a protected copy of this configuration and the secret files in your secret manager.
5. If you operate an authorized GitHub App, configure its settings according to the [GitHub automation guide](github-automation.md). Set `CODEPULSE_GITHUB_KEY_FILE` to a host key file readable by container group 1000 and append `-f compose.github-app.yaml` to the command array below. Store optional OAuth and webhook credentials in the protected environment file. Restrict access to the host and Docker daemon because Docker operators can inspect container settings.
6. Pull the release, start the stack and check the public readiness endpoint. Caddy handles ACME and HTTPS redirects. Keep the host ports at 80 and 443 for this public configuration. [Caddy automatic HTTPS configuration](https://caddyserver.com/docs/automatic-https)

```bash
stack=(docker compose --env-file .env.production -f compose.yaml -f compose.production.yaml)
"${stack[@]}" config --quiet
"${stack[@]}" pull
"${stack[@]}" up -d --no-build --wait --wait-timeout 180
"${stack[@]}" ps -a
"${stack[@]}" exec -T edge caddy validate --config /etc/caddy/Caddyfile
curl --fail --show-error https://codepulse.example.com/api/v1/health/ready
```

The migration service must exit successfully before the API and worker start. The edge and frontend have health probes, the API checks database connectivity, and the worker records a heartbeat after polling the job store. Treat the VM as a single point of failure. For operations, watch available disk space, memory during training, pending jobs, and external readiness. Keep MLflow on the private Compose network. A newly provisioned instance needs an approved model with suitable data before it can return predictions. See the [model training and approval guide](mlops.md).

## Logs and upgrades

Use `"${stack[@]}" logs --since 30m edge web api worker migrate db mlflow`. Docker rotates each service's local logs at roughly 10 MB per file, retaining up to three files. The API emits JSON with severity, request ID, HTTP route, status and duration. Reverse-proxy configuration avoids logging authorization values and query strings. Keep exported logs private and set retention in your own log store if you need longer history.

Before each upgrade, record the current API and web digests, configuration revision, database revision and backup location. Pause traffic and workers for the backup below, then update the digests and configuration together. Run the deployment commands again and check the migration logs, readiness endpoint, login and worker.

## Backups and rollback

Run this example from a Bash shell on the deployment host. Take the backup in a maintenance window. Pause incoming traffic and jobs, wait for active work to finish, then stop the writers. The example assumes the default database and operator names. Change both arguments if you customized `POSTGRES_DB` or `POSTGRES_USER`.

```bash
set -euo pipefail
umask 077
backup="backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup"
"${stack[@]}" stop edge web api worker mlflow
"${stack[@]}" exec -T db pg_dump -U codepulse -d codepulse -Fc > "$backup/postgres.dump"
"${stack[@]}" run --rm --no-deps -T --entrypoint tar mlflow -C /mlflow-data -cf - . > "$backup/mlflow.tar"
"${stack[@]}" run --rm --no-deps -T --entrypoint tar worker -C /home/appuser/jobs -cf - . > "$backup/jobs.tar"
"${stack[@]}" run --rm --no-deps -T --entrypoint tar edge -cf - /data /config > "$backup/tls.tar"
(cd "$backup" && sha256sum postgres.dump mlflow.tar jobs.tar tls.tar > SHA256SUMS)
"${stack[@]}" up -d --no-build --wait --wait-timeout 180
```

Encrypt the backup before copying it to a separate host or storage account. Back up the release manifest and secrets through their protected stores. The TLS archive contains private keys. Verify checksums and periodically rehearse restoration with a separate Compose project and fresh volumes. The PostgreSQL dump includes the application schema and data. To restore it, start an empty PostgreSQL cluster at the backed-up version, run Alembic/bootstrap once so cluster roles exist, and create an empty restore database owned by the migration user. Copy the dump into the restore database container and run `pg_restore --exit-on-error -U codepulse -d codepulse_restore /tmp/postgres.dump`. Configure the test stack to use the restored database and run migrations against it. Restore trusted archives to their corresponding empty volumes at the same mount paths, with all writers stopped. Run readiness, sign-in, and an MLflow or worker check before directing traffic to a recovered environment.

For an image-only rollback, confirm the old release supports the current database schema. Restore the previous configuration and both digests, then pull and recreate the services. If the schema is incompatible, restore a verified pre-upgrade backup into a fresh environment using the previous releases. Confirm the recovery point with the operator before switching traffic because writes after the backup may need reconciliation.

## Verification on Windows 11

On 28 November 2026, Docker Desktop's Linux Engine 29.7.2 and Compose 5.3.1 built and started both application images with PostgreSQL, MLflow and the worker. Alembic reached revision `0009`, and its schema check reported no pending changes. The same images ran in the production topology. A local Caddy certificate verified against its internal CA, HTTP redirected to HTTPS, and registration issued a Secure, HttpOnly refresh cookie. The restricted database login supported organization creation, and a queued training job produced a candidate and an MLflow run. The PostgreSQL dump restored into a separate database, all three volume archive commands succeeded, and the production services were healthy after restarting.

The backend suite returned 74 passed and 3 skipped. The Docker sandbox test was one of the skips and passed when run separately with Docker enabled. Two live GitHub REST tests remained opt-in. The frontend returned 7 component tests and 18 browser tests passed. Ruff, ESLint, Prettier, the TypeScript check, the production web build and local GitHub Actions syntax validation passed.

## Cloud verification still required

Run public DNS and ACME certificate issuance, firewall and SSH restrictions, private registry access if used, production credential setup, off-host backup and a restore drill on the authorized target. GitHub-hosted CI and GHCR publication require the repository configuration and an authorized workflow run.
