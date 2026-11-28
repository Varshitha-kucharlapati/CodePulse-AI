# Contributing to CodePulse AI

Start with the [system architecture](docs/architecture.md) and [local setup guide](docs/setup.md). Check the [third-party notices](docs/third-party.md) before adding or redistributing datasets, code or model weights. The project license is pending a decision by the copyright holder.

## Development workflow

1. Use Python 3.12, Node.js 22.17 or later in the Node 22 series, and Docker Compose v2.24.4 or later. Work from the repository root. Copy `.env.example` to `.env` if needed.
2. Create a virtual environment and install `testing/requirements.txt` using that environment's Python. On Windows, use `py -3.12 -m venv .venv` and run `.venv\Scripts\python.exe`. On Linux, use `python3.12 -m venv .venv` and activate it with `. .venv/bin/activate`.
3. Run `npm ci` and `docker compose up -d --build --wait`. Keep live integrations and deployments in an authorized test environment.
4. Keep a change focused. Describe the problem, the affected API or UI behavior, data or migration implications, and the checks you ran. Include screenshots for visual changes with credentials and private data removed.

## Checks

Use the Python command from your virtual environment. In PowerShell, use `npm.cmd` if script policy blocks `npm`.

```sh
python -m pip install -r testing/requirements.txt
python -m pip check
python -m ruff check .
python -m ruff format --check .
python -m pytest -q -rs
npm run lint
npm run format:check
npm run test:components -w frontend
npm run build
npx playwright install chromium
npm run test:e2e -w frontend -- --workers=1
docker compose exec -T api python -m alembic check
```

For PostgreSQL integration tests, set `CODEPULSE_TEST_POSTGRES=1` in the same shell as pytest. PowerShell uses `$env:CODEPULSE_TEST_POSTGRES = '1'`. Bash uses `export CODEPULSE_TEST_POSTGRES=1`. Use disposable database resources because the suite creates and drops its own test databases. Live GitHub and the Docker sandbox are additional explicit opt-ins. [Test matrix and commands](docs/qa-verification.md)

## Change contracts carefully

- **Database.** Include an Alembic migration for schema changes. Exercise fresh initialization and upgrade from the previous revision, and cover tenant isolation with backend tests.
- **API and UI.** Extend OpenAPI schemas and regenerate or update consumers as needed. Keep access checks in services, preserve authoritative API error states, and use clearly labeled demo inputs.
- **Models and data.** Preserve split definitions and feature availability rules. Keep generated experiments separate from checked-in reference files until validated. Record the configuration, cohort, hashes, baseline comparison and measured limitations.
- **Security.** Keep secrets and private logs out of issues, traces and screenshots. Use a private channel authorized by the maintainer when reporting a suspected vulnerability.

See the [API guide](docs/api-v1.md), [model card](docs/model-card.md) and [deployment runbook](docs/deployment.md).
