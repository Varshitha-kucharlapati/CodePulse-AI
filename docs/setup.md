# Windows 11 and Linux setup

Use Docker Compose v2.24.4 or later. Run all commands from the repository root.

## Windows 11 with Docker Desktop

1. Open PowerShell and run `wsl --status`. If WSL is missing, open PowerShell as administrator, run `wsl --install`, and restart Windows when prompted. Run `wsl --update` to install the current WSL release.
2. Install Docker Desktop for Windows. Open it from the Start menu, enable the WSL 2 engine under **Settings → General**, and use Linux containers. Wait for the engine to start. [Docker Desktop WSL 2 instructions](https://docs.docker.com/desktop/features/wsl/)
3. Open PowerShell in the CodePulse repository and confirm that `docker version` shows a **Server** section. Check the Compose version, copy the development environment if needed, then build and start the stack.

```powershell
docker version
docker compose version
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps -a
Invoke-RestMethod http://localhost:5173/api/v1/health/ready
```

4. Open [CodePulse AI](http://localhost:5173). The readiness response should report `status: ok` and `database: up`. The `migrate` container should show `Exited (0)`. PostgreSQL, API, frontend, MLflow and worker should show `healthy`.

If Docker shows only the client version, wait for the Linux engine in Docker Desktop and rerun `docker version`. If the stack reports an occupied port, edit the corresponding port in `.env`. When changing `WEB_PORT`, also update `AUTH_PUBLIC_ORIGIN` so browser login uses the new origin.

## Linux with Docker Engine

Start Docker Engine and install its Compose plugin. Run the same workflow from a shell.

```sh
test -f .env || cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps -a
curl --fail http://localhost:5173/api/v1/health/ready
```

The loopback-only API is at [API documentation](http://localhost:8000/api/v1/docs) and [liveness](http://localhost:8000/api/v1/health/live). [MLflow](http://localhost:5000) is also available locally.

PostgreSQL uses host port 55432 by default. Set database credentials before the first startup. PostgreSQL uses initialization variables only on an empty volume. Use ports `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`, and `MLFLOW_PORT` to resolve local conflicts.

If you provision PostgreSQL outside Compose, create the CodePulse database with UTF-8 encoding. The API's readiness endpoint rejects other encodings because GitHub commits, patches, and authors can contain Unicode.

Inspect startup with `docker compose logs --tail 100 migrate db api worker web mlflow`. Run `docker compose exec -T api python -m alembic check` to check the schema. The migration service runs before the API and worker. To build without starting services, use `docker compose build api web`. The API image is also used by the migration service and worker.

Use `docker compose down` to stop the stack and retain PostgreSQL, MLflow, and worker job data. For an Internet-facing deployment, follow the [cloud deployment guide](deployment.md).

## Develop with host runtimes

Install Python 3.12 and Node.js 22.17 or later within the Node 22 series. Create `.env` as above. If the full stack is running, run `docker compose stop web api` to release their ports, then start PostgreSQL with `docker compose up -d --wait db`.

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r testing/requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
npm.cmd ci
.\.venv\Scripts\python.exe -m backend
```

In a second PowerShell window, run `npm.cmd run dev`.

Linux:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r testing/requirements.txt
python -m alembic upgrade head
npm ci
python -m backend
```

In a second terminal, run `npm run dev`. Vite reads the root `.env` for `WEB_PORT` and `API_PORT` and proxies requests to the host API. Set `API_PROXY_TARGET` in `.env` if the development API runs elsewhere. The API accepts `POSTGRES_HOST` for an external database and defaults to `127.0.0.1` on the host.

## Check and format the code

On Windows, use `.venv\Scripts\python.exe` for `python` and `npm.cmd` for `npm`.

```sh
python -m pip check
python -m ruff check .
python -m ruff format --check .
python -m pytest
npm run lint
npm run format:check
npm run build
docker compose config --quiet
```

Apply formatting with `python -m ruff format .` and `npm run format`.

The npm workspace uses the root `package-lock.json`. For Python, edit the relevant `.in` file and regenerate the pinned runtime and test requirements with the installed pip-tools:

```sh
python -m piptools compile --output-file backend/requirements.txt backend/requirements.in
python -m piptools compile --constraint backend/requirements.txt --output-file testing/requirements.txt testing/requirements.in
```
