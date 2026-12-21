"""Add recruiting tasks and reminder state."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0009"
down_revision = "20261220_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("recruiting_tasks",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reminded_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_task_tenant_application"))
    for column in ("tenant_id", "application_id", "due_at"):
        op.create_index(f"ix_recruiting_tasks_{column}", "recruiting_tasks", [column])


def downgrade() -> None:
    op.drop_table("recruiting_tasks")
