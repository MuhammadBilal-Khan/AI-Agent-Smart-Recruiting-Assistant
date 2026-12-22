"""Add workflow automation rules and durable job payload/error state."""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0016"
down_revision = "20261221_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "automation_rules",
        sa.Column("rule_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("rule_key", sa.String(100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(100), nullable=False),
        sa.Column("condition", sa.JSON(), nullable=False),
        sa.Column("action", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_automation_tenant_creator_membership",
        ),
        sa.UniqueConstraint("tenant_id", "rule_key", "version", name="uq_automation_tenant_key_version"),
    )
    op.create_index("ix_automation_rules_tenant_id", "automation_rules", ["tenant_id"])
    op.add_column("background_jobs", sa.Column("payload", sa.JSON(), nullable=True))
    op.add_column("background_jobs", sa.Column("last_error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("background_jobs", "last_error")
    op.drop_column("background_jobs", "payload")
    op.drop_index("ix_automation_rules_tenant_id", table_name="automation_rules")
    op.drop_table("automation_rules")
