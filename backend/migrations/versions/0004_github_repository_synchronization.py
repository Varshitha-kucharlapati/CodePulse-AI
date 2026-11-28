"""GitHub repository synchronization

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ci_builds", sa.Column("github_run", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("ci_builds", sa.Column("conclusion", sa.String(length=32), nullable=True))
    op.add_column("ci_builds", sa.Column("test_import_state", sa.String(length=32), nullable=True))
    op.add_column("code_changes", sa.Column("patch", sa.Text(), nullable=True))
    op.add_column("code_changes", sa.Column("patch_state", sa.String(length=20), nullable=True))
    op.add_column("commits", sa.Column("github_files_complete", sa.Boolean(), nullable=True))
    op.add_column(
        "pull_requests", sa.Column("github_updated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "pull_requests",
        sa.Column("github_files", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column("github_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column("github_sync", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.alter_column("repositories", "installation_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("ci_builds", "commit_sha", existing_type=sa.String(64), nullable=True)
    op.alter_column("test_executions", "attempt", existing_type=sa.Integer(), type_=sa.BigInteger())
    for table, columns in {
        "commits": "github_files_complete",
        "code_changes": "kind, additions, deletions, previous_file_id, patch, patch_state",
    }.items():
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO codepulse_runtime")
        scope = (
            "organization_id = nullif(current_setting('codepulse.organization_id', true), '')::uuid"
            " AND current_setting('codepulse.can_write', true) = 'true'"
        )
        op.execute(
            f"CREATE POLICY github_update ON {table} FOR UPDATE TO codepulse_runtime "
            f"USING ({scope}) WITH CHECK ({scope})"
        )


def downgrade():
    op.execute("DROP POLICY github_update ON code_changes")
    op.execute("DROP POLICY github_update ON commits")
    op.execute("REVOKE UPDATE (github_files_complete) ON commits FROM codepulse_runtime")
    op.execute(
        "REVOKE UPDATE (kind, additions, deletions, previous_file_id, patch, patch_state) "
        "ON code_changes FROM codepulse_runtime"
    )
    op.alter_column("test_executions", "attempt", existing_type=sa.BigInteger(), type_=sa.Integer())
    op.alter_column("ci_builds", "commit_sha", existing_type=sa.String(64), nullable=False)
    op.alter_column("repositories", "installation_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("repositories", "github_sync")
    op.drop_column("repositories", "github_metadata")
    op.drop_column("pull_requests", "github_files")
    op.drop_column("pull_requests", "github_updated_at")
    op.drop_column("commits", "github_files_complete")
    op.drop_column("code_changes", "patch_state")
    op.drop_column("code_changes", "patch")
    op.drop_column("ci_builds", "test_import_state")
    op.drop_column("ci_builds", "conclusion")
    op.drop_column("ci_builds", "github_run")
