"""github delivery queue

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "github_deliveries",
        sa.Column("delivery_uuid", sa.Uuid(), nullable=False),
        sa.Column("event_key", sa.String(length=64), nullable=False),
        sa.Column("installation_number", sa.BigInteger(), nullable=False),
        sa.Column("event", sa.String(length=16), nullable=False),
        sa.Column("head_sha", sa.String(length=64), nullable=False),
        sa.Column("base_sha", sa.String(length=64), nullable=True),
        sa.Column("pull_number", sa.BigInteger(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "publication",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event IN ('push', 'pull_request')", name=op.f("ck_github_deliveries_event")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_github_deliveries_status"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "repository_id"],
            ["repositories.organization_id", "repositories.id"],
            name=op.f("fk_github_deliveries_organization_id_repository_id_repositories"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_github_deliveries_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_github_deliveries")),
        sa.UniqueConstraint(
            "organization_id",
            "repository_id",
            "delivery_uuid",
            name=op.f("uq_github_deliveries_organization_id_repository_id_delivery_uuid"),
        ),
        sa.UniqueConstraint(
            "organization_id",
            "repository_id",
            "event_key",
            name=op.f("uq_github_deliveries_organization_id_repository_id_event_key"),
        ),
    )
    op.create_index(
        op.f("ix_github_deliveries_organization_id_id"),
        "github_deliveries",
        ["organization_id", "id"],
        unique=False,
    )
    op.create_index(
        "ix_github_deliveries_queue", "github_deliveries", ["available_at", "id"], unique=False
    )

    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_automation') THEN
                CREATE ROLE codepulse_automation NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_automation'
                       AND (rolsuper OR rolbypassrls OR rolcanlogin OR rolcreaterole
                            OR rolcreatedb)) THEN
                RAISE EXCEPTION 'codepulse_automation must be an unprivileged NOLOGIN role';
            END IF;
        END
        $$
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO codepulse_automation")
    op.execute("""
        GRANT SELECT (id, organization_id, installation_id, github_repository_id)
        ON repositories TO codepulse_automation
    """)
    op.execute("""
        GRANT SELECT (id, organization_id, github_installation_id, suspended_at)
        ON github_installations TO codepulse_automation
    """)
    op.execute("""
        CREATE POLICY automation_lookup ON repositories FOR SELECT TO codepulse_automation
        USING (installation_id IS NOT NULL)
    """)
    op.execute("""
        CREATE POLICY automation_lookup ON github_installations FOR SELECT TO codepulse_automation
        USING (suspended_at IS NULL)
    """)
    op.execute("ALTER TABLE github_deliveries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE github_deliveries FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT ON github_deliveries TO codepulse_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE ON github_deliveries TO codepulse_automation")
    op.execute("""
        CREATE POLICY automation_access ON github_deliveries FOR ALL TO codepulse_automation
        USING (true) WITH CHECK (true)
    """)
    op.execute("""
        CREATE POLICY runtime_select ON github_deliveries FOR SELECT TO codepulse_runtime
        USING (organization_id =
               nullif(current_setting('codepulse.organization_id', true), '')::uuid)
    """)
    op.execute("""
        CREATE TRIGGER codepulse_touch_updated_at BEFORE UPDATE ON github_deliveries
        FOR EACH ROW EXECUTE FUNCTION codepulse_touch_updated_at()
    """)


def downgrade():
    for table in ("repositories", "github_installations"):
        op.execute(f"DROP POLICY automation_lookup ON {table}")
    op.execute("""
        REVOKE SELECT (id, organization_id, installation_id, github_repository_id)
        ON repositories FROM codepulse_automation
    """)
    op.execute("""
        REVOKE SELECT (id, organization_id, github_installation_id, suspended_at)
        ON github_installations FROM codepulse_automation
    """)
    op.drop_index("ix_github_deliveries_queue", table_name="github_deliveries")
    op.drop_index(op.f("ix_github_deliveries_organization_id_id"), table_name="github_deliveries")
    op.drop_table("github_deliveries")
