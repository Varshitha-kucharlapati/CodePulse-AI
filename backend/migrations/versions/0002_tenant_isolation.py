"""Enforce tenant isolation and database-managed timestamps."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "organization_memberships",
    "github_installations",
    "repositories",
    "branches",
    "commits",
    "pull_requests",
    "source_files",
    "code_changes",
    "dependency_relationships",
    "ci_builds",
    "test_cases",
    "test_executions",
    "software_failures",
    "feature_snapshots",
    "risk_predictions",
    "model_versions",
    "test_recommendations",
    "explainability_results",
    "notifications",
    "audit_logs",
)
ALL_TABLES = ("users", "organizations", *TENANT_TABLES)
WRITABLE_TABLES = tuple(table for table in TENANT_TABLES if table != "organization_memberships")
UPDATABLE_TABLES = (
    "github_installations",
    "repositories",
    "branches",
    "pull_requests",
    "ci_builds",
    "test_cases",
    "test_executions",
    "notifications",
)
ORG = "nullif(current_setting('codepulse.organization_id', true), '')::uuid"
ACTOR = "nullif(current_setting('codepulse.actor_id', true), '')::uuid"
CAN_WRITE = "(current_setting('codepulse.can_write', true) = 'true')"


def upgrade():
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_runtime') THEN
                CREATE ROLE codepulse_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_runtime'
                AND (rolsuper OR rolbypassrls OR rolcanlogin OR rolcreaterole OR rolcreatedb)
            ) THEN
                RAISE EXCEPTION 'codepulse_runtime must be an unprivileged NOLOGIN role';
            END IF;
        END;
        $$
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO codepulse_runtime")
    op.execute("""
        CREATE FUNCTION codepulse_touch_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := statement_timestamp();
            RETURN NEW;
        END;
        $$
    """)

    for table in ALL_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT ON {table} TO codepulse_runtime")
        op.execute(
            f"CREATE TRIGGER codepulse_touch_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION codepulse_touch_updated_at()"
        )

    op.execute(
        "CREATE POLICY runtime_select ON users FOR SELECT TO codepulse_runtime "
        f"USING (id = {ACTOR})"
    )
    op.execute(
        "CREATE POLICY runtime_select ON organizations FOR SELECT TO codepulse_runtime "
        f"USING (id = {ORG})"
    )
    for table in TENANT_TABLES:
        scoped = f"organization_id = {ORG}"
        op.execute(
            f"CREATE POLICY runtime_select ON {table} FOR SELECT TO codepulse_runtime "
            f"USING ({scoped})"
        )
        if table in WRITABLE_TABLES:
            actor_check = (
                f" AND actor_id IS NOT DISTINCT FROM {ACTOR}" if table == "audit_logs" else ""
            )
            op.execute(f"GRANT INSERT ON {table} TO codepulse_runtime")
            op.execute(
                f"CREATE POLICY runtime_insert ON {table} FOR INSERT TO codepulse_runtime "
                f"WITH CHECK ({scoped} AND {CAN_WRITE}{actor_check})"
            )
        if table in UPDATABLE_TABLES:
            op.execute(f"GRANT UPDATE ON {table} TO codepulse_runtime")
            op.execute(
                f"CREATE POLICY runtime_update ON {table} FOR UPDATE TO codepulse_runtime "
                f"USING ({scoped} AND {CAN_WRITE}) WITH CHECK ({scoped} AND {CAN_WRITE})"
            )


def downgrade():
    for table in reversed(ALL_TABLES):
        op.execute(f"DROP TRIGGER codepulse_touch_updated_at ON {table}")
        for policy in ("runtime_update", "runtime_insert", "runtime_select"):
            op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute(f"REVOKE ALL PRIVILEGES ON {table} FROM codepulse_runtime")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION codepulse_touch_updated_at()")
    # The role is cluster-wide and can be used by other CodePulse databases.
