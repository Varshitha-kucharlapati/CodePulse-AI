# PostgreSQL database

CodePulse uses PostgreSQL 17, SQLAlchemy 2, and Alembic. The schema has 22 domain tables and 6 authentication tables. UUIDs identify rows, and PostgreSQL maintains UTC-aware creation and update timestamps. Composite keys preserve repository and organization boundaries even when an application supplies an incorrect foreign ID.

| Area                     | Tables and relationships                                                                                                                                                                                                                                                                                          |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Identity and GitHub      | Users join organizations through memberships. GitHub installations belong to one organization and provide access to its repositories.                                                                                                                                                                             |
| Source control           | Repositories contain branches, commits, pull requests, and source file identities. Branch heads and pull request commit references are scoped to the repository. A pull request head fetched from a fork can be recorded in the base repository's commit namespace.                                               |
| Changes and dependencies | Code changes identify the commit and the affected file, plus the previous file for a rename or copy. Dependency relationships are directed edges between source files at a particular commit.                                                                                                                     |
| CI and failures          | CI builds identify a repository commit and run attempt. Executions link a build and test case. A software failure links to its build and can reference an execution in that build.                                                                                                                                |
| Risk and explainability  | Feature snapshots belong to a commit. Each prediction stores that commit SHA and the foreign key to an immutable organization-scoped model version. The snapshot must match the same repository and commit. Recommendations link predictions to test cases, and explainability results link to their predictions. |
| Operations               | Notifications reference an organization membership. Audit events capture the tenant, actor, action, resource identity, and event details.                                                                                                                                                                         |

Provider identifiers, external test keys, and artifact version labels have uniqueness constraints at their applicable scope. JSONB is used for versioned feature inputs, explanations, notification payloads, and audit details. The relational keys and provenance fields are indexed and stored as columns.

See [Authentication and authorization](authentication.md) for credentials, sessions, OAuth, and API permissions.

## Organization isolation

Application code should open a transaction with `organization_session(engine, organization_id, actor_id)`. Supply the user ID from verified authentication. The transaction verifies membership, assigns the database runtime role, and sets transaction-local organization and actor context. Viewers can read scoped rows. Other members can create and update records within the limits of the runtime role. The transaction resets its context on commit or rollback.

PostgreSQL applies row-level security in addition to repository query filters. Composite foreign keys prevent cross-organization and cross-repository references. Users can read their own user record. The runtime can read memberships but administrative code provisions them. An actor of `None` grants trusted internal jobs write access to the selected organization. Keep that call path internal. The application role and its login are trusted to set transaction context and must be available only to trusted server processes.

Use `OrganizationRepository` for scoped lookup, cursor pagination, and insertion. Use `PredictionService` to write a prediction, recommendations, explanations, and its audit event atomically. The runtime role cannot update model versions, feature snapshots, predictions, or audit events, and it cannot delete rows. Use `OrganizationProvisioningService` from a privileged process for user registration and organization creation with an owner.

For production, use separate database logins. The migration login owns the database objects and needs permission to provision the runtime role, or a DBA can pre-create the role. Grant the application login membership in `codepulse_runtime` with permission to set the role. Keep the application login free of table ownership, superuser, and RLS bypass privileges. Reserve privileged provisioning credentials for administrative workflows. These logins can each use the `POSTGRES_*` settings in their own process. The Compose configuration uses the local PostgreSQL administrator for migrations and development connectivity.

## Migrations

From the repository root, `docker compose up --build --wait` starts PostgreSQL, runs `alembic upgrade head` in the one-shot migration service, then starts the API and frontend. Use `docker compose logs migrate` to check the revision applied.

For host development, start PostgreSQL and use the project's Python environment:

```sh
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

On Windows PowerShell, use `.\.venv\Scripts\python.exe` in place of `python`. Revise models and create a new revision with `python -m alembic revision --autogenerate -m "Describe change"`. Review the generated operations and include any required policy or privilege changes explicitly. Test downgrades against a disposable database because schema downgrades can remove stored data.

## Integration tests

The suite creates and drops a randomly named database. It uses the same `POSTGRES_*` settings as the app and needs a disposable PostgreSQL server or local Compose database with a login that can create databases, manage the runtime role, and seed fixtures through RLS.

Windows PowerShell:

```powershell
$env:CODEPULSE_TEST_POSTGRES = '1'
.\.venv\Scripts\python.exe -m pytest
```

Linux:

```sh
CODEPULSE_TEST_POSTGRES=1 python -m pytest
```
