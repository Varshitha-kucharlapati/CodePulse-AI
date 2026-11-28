"""Approved model deployments and inference telemetry."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("model_versions", sa.Column("registry_info", JSONB()))
    tenant = (
        "organization_id = nullif(current_setting('codepulse.organization_id', true), '')::uuid"
    )
    op.execute(
        "GRANT UPDATE (registry_info, artifact_uri, updated_at) "
        "ON model_versions TO codepulse_runtime"
    )
    op.execute(f"""
        CREATE POLICY model_registry_once ON model_versions FOR UPDATE TO codepulse_runtime
        USING ({tenant} AND registry_info IS NULL
               AND current_setting('codepulse.can_write', true) = 'true')
        WITH CHECK ({tenant} AND registry_info IS NOT NULL
                    AND current_setting('codepulse.can_write', true) = 'true')
    """)
    op.add_column("risk_predictions", sa.Column("inference_ms", sa.Float()))
    op.add_column("risk_predictions", sa.Column("decision_threshold", sa.Float()))
    op.add_column("risk_predictions", sa.Column("inference_source", sa.String(16)))
    op.create_check_constraint(
        op.f("ck_risk_predictions_inference_ms"), "risk_predictions", "inference_ms >= 0"
    )
    op.create_check_constraint(
        op.f("ck_risk_predictions_decision_threshold"),
        "risk_predictions",
        "decision_threshold BETWEEN 0 AND 1",
    )
    op.create_check_constraint(
        op.f("ck_risk_predictions_inference_source"),
        "risk_predictions",
        "inference_source IN ('api', 'github')",
    )
    op.create_index(
        "ix_risk_predictions_organization_id_created_at_id",
        "risk_predictions",
        ["organization_id", "created_at", "id"],
    )
    op.create_table(
        "model_deployments",
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("model_version_id", sa.Uuid()),
        sa.Column("approved_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "model_version_id"],
            ["model_versions.organization_id", "model_versions.id"],
        ),
        sa.UniqueConstraint("organization_id", "generation"),
        sa.CheckConstraint("action IN ('promote', 'rollback')", name="action"),
        sa.CheckConstraint("action = 'rollback' OR model_version_id IS NOT NULL", name="target"),
    )
    op.execute("ALTER TABLE model_deployments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE model_deployments FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT ON model_deployments TO codepulse_runtime")
    op.execute(f"""
        CREATE POLICY deployment_read ON model_deployments FOR SELECT TO codepulse_runtime
        USING ({tenant})
    """)
    op.execute(f"""
        CREATE POLICY deployment_insert ON model_deployments FOR INSERT TO codepulse_runtime
        WITH CHECK ({tenant} AND current_setting('codepulse.can_write', true) = 'true'
                    AND approved_by = nullif(current_setting('codepulse.actor_id', true), '')::uuid)
    """)


def downgrade():
    op.drop_table("model_deployments")
    op.drop_index(
        "ix_risk_predictions_organization_id_created_at_id", table_name="risk_predictions"
    )
    for column in ("inference_source", "decision_threshold", "inference_ms"):
        op.drop_constraint(op.f(f"ck_risk_predictions_{column}"), "risk_predictions", type_="check")
        op.drop_column("risk_predictions", column)
    op.execute("DROP POLICY model_registry_once ON model_versions")
    op.execute(
        "REVOKE UPDATE (registry_info, artifact_uri, updated_at) "
        "ON model_versions FROM codepulse_runtime"
    )
    op.drop_column("model_versions", "registry_info")
