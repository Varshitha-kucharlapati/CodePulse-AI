"""Restrict notification receipt access and read-state writes to the recipient."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ORG = "nullif(current_setting('codepulse.organization_id', true), '')::uuid"
ACTOR = "nullif(current_setting('codepulse.actor_id', true), '')::uuid"
RECIPIENT = f"organization_id = {ORG} AND (recipient_id = {ACTOR} OR {ACTOR} IS NULL)"


def upgrade():
    op.execute(f"ALTER POLICY runtime_select ON notifications USING ({RECIPIENT})")
    op.execute(
        f"ALTER POLICY runtime_update ON notifications USING ({RECIPIENT}) WITH CHECK ({RECIPIENT})"
    )
    op.execute("REVOKE UPDATE ON notifications FROM codepulse_runtime")
    op.execute("GRANT UPDATE (read_at) ON notifications TO codepulse_runtime")


def downgrade():
    can_write = f"organization_id = {ORG} AND current_setting('codepulse.can_write', true) = 'true'"
    op.execute(f"ALTER POLICY runtime_select ON notifications USING (organization_id = {ORG})")
    op.execute(
        f"ALTER POLICY runtime_update ON notifications USING ({can_write}) WITH CHECK ({can_write})"
    )
    op.execute("REVOKE UPDATE (read_at) ON notifications FROM codepulse_runtime")
    op.execute("GRANT UPDATE ON notifications TO codepulse_runtime")
