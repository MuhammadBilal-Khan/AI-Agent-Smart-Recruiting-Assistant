"""Add durable background job records."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0011"
down_revision = "20261220_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("background_jobs",
        sa.Column("job_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("dedup_key", sa.String(150), nullable=False),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "dedup_key", name="uq_job_tenant_dedup"))
    op.create_index("ix_background_jobs_tenant_id", "background_jobs", ["tenant_id"])
    op.create_index("ix_background_jobs_available_at", "background_jobs", ["available_at"])


def downgrade() -> None:
    op.drop_table("background_jobs")
