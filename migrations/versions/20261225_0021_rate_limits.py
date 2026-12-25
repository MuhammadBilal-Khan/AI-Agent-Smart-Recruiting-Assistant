"""Add shared counters for public application rate limits.

Revision ID: 20261225_0021
Revises: 20261225_0020
"""

from alembic import op
import sqlalchemy as sa


revision = "20261225_0021"
down_revision = "20261225_0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_counters",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("bucket", sa.String(100), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
    )
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE public.rate_limit_counters ENABLE ROW LEVEL SECURITY")
    op.execute(
        """CREATE POLICY tenant_isolation ON public.rate_limit_counters
           USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
           WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.rate_limit_counters TO recruitrag_app")


def downgrade() -> None:
    op.drop_table("rate_limit_counters")
