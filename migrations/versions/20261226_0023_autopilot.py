"""Add automatic assessment, autopilot settings, and interview booking links.

Revision ID: 20261226_0023
Revises: 20261225_0022
"""

from alembic import op
import sqlalchemy as sa


revision = "20261226_0023"
down_revision = "20261225_0022"
branch_labels = None
depends_on = None

TABLES = ("autopilot_settings", "application_assessments", "booking_links")


def upgrade() -> None:
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "autopilot_settings",
        sa.Column("requisition_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("advance_score", sa.Integer(), nullable=False),
        sa.Column("decline_score", sa.Integer(), nullable=False),
        sa.Column("interviewer", sa.String(200), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("weekdays", sa.JSON(), nullable=False),
        sa.Column("start_hour", sa.Integer(), nullable=False),
        sa.Column("end_hour", sa.Integer(), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("updated_at", timestamp, nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "requisition_id"], ["requisitions.tenant_id", "requisitions.requisition_id"],
                                ondelete="CASCADE", name="fk_autopilot_tenant_requisition"),
    )
    op.create_table(
        "application_assessments",
        sa.Column("application_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("recommendation", sa.String(20), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("details_encrypted", sa.Text(), nullable=False),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("reviewed_at", timestamp, nullable=True),
        sa.Column("reviewed_by", sa.String(255), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_assessment_tenant_application"),
    )
    op.create_table(
        "booking_links",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("expires_at", timestamp, nullable=False),
        sa.Column("interview_id", sa.String(36), nullable=True),
        sa.Column("created_at", timestamp, nullable=False),
        sa.UniqueConstraint("tenant_id", "application_id", name="uq_booking_tenant_application"),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_booking_tenant_application"),
    )
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""CREATE POLICY tenant_isolation ON public.{table}
                USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO recruitrag_app")
    op.execute("GRANT UPDATE (status, sent_at) ON public.candidate_communications TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE UPDATE (status, sent_at) ON public.candidate_communications FROM recruitrag_app")
    for table in reversed(TABLES):
        op.drop_table(table)
