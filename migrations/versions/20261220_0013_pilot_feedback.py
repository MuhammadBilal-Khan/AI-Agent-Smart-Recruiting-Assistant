"""Add pilot feedback records."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0013"
down_revision = "20261220_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("pilot_feedback",
        sa.Column("feedback_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("submitted_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_pilot_feedback_tenant_id", "pilot_feedback", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("pilot_feedback")
