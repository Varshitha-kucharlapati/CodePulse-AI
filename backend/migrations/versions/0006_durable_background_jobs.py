"""durable background jobs

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "background_jobs",
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("dedupe_key", sa.String(length=120), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
            "jsonb_typeof(payload) = 'object'", name=op.f("ck_background_jobs_payload_object")
        ),
        sa.CheckConstraint(
            "kind IN ('repository_sync', 'model_training')", name=op.f("ck_background_jobs_kind")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_background_jobs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "repository_id"],
            ["repositories.organization_id", "repositories.id"],
            name=op.f("fk_background_jobs_organization_id_repository_id_repositories"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "requested_by"],
            ["organization_memberships.organization_id", "organization_memberships.user_id"],
            name=op.f("fk_background_jobs_organization_id_requested_by_organization_memberships"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_background_jobs_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_background_jobs")),
    )
    op.create_index(
        op.f("ix_background_jobs_organization_id_id"),
        "background_jobs",
        ["organization_id", "id"],
        unique=False,
    )
    op.create_index(
        "ix_background_jobs_queue",
        "background_jobs",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "uq_background_jobs_active_key",
        "background_jobs",
        ["organization_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_job_worker') THEN
                CREATE ROLE codepulse_job_worker NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codepulse_job_worker'
                       AND (rolsuper OR rolbypassrls OR rolcanlogin
                            OR rolcreaterole OR rolcreatedb))
            THEN
                RAISE EXCEPTION 'codepulse_job_worker must be an unprivileged NOLOGIN role';
            END IF;
        END
        $$
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO codepulse_job_worker")
    op.execute("ALTER TABLE background_jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE background_jobs FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT ON background_jobs TO codepulse_runtime")
    op.execute("""
        GRANT SELECT, UPDATE (status, result, error_code, started_at, finished_at)
        ON background_jobs TO codepulse_job_worker
    """)
    op.execute("""
        CREATE POLICY tenant_job_read ON background_jobs FOR SELECT TO codepulse_runtime
        USING (organization_id =
               nullif(current_setting('codepulse.organization_id', true), '')::uuid)
    """)
    op.execute("""
        CREATE POLICY tenant_job_insert ON background_jobs FOR INSERT TO codepulse_runtime
        WITH CHECK (
            organization_id = nullif(current_setting('codepulse.organization_id', true), '')::uuid
            AND requested_by = nullif(current_setting('codepulse.actor_id', true), '')::uuid
            AND current_setting('codepulse.can_write', true) = 'true'
            AND status = 'queued' AND result IS NULL AND error_code IS NULL
            AND started_at IS NULL AND finished_at IS NULL
        )
    """)
    op.execute("""
        CREATE POLICY worker_jobs ON background_jobs FOR ALL TO codepulse_job_worker
        USING (true) WITH CHECK (true)
    """)
    op.execute("""
        CREATE TRIGGER codepulse_touch_updated_at BEFORE UPDATE ON background_jobs
        FOR EACH ROW EXECUTE FUNCTION codepulse_touch_updated_at()
    """)


def downgrade():
    op.drop_index(
        "uq_background_jobs_active_key",
        table_name="background_jobs",
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_index(
        "ix_background_jobs_queue",
        table_name="background_jobs",
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_index(op.f("ix_background_jobs_organization_id_id"), table_name="background_jobs")
    op.drop_table("background_jobs")
