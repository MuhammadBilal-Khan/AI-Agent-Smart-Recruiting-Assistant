"""Create encrypted organization-scoped screening and audit tables.

Revision ID: 20261215_0001
Revises:
"""

from alembic import op
import sqlalchemy as sa

revision = "20261215_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "screening_runs",
        sa.Column("run_id", sa.String(length=32), primary_key=True),
        sa.Column("organization_id", sa.String(length=128), nullable=False),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_title", sa.String(length=500), nullable=False),
        sa.Column("backend", sa.String(length=40), nullable=False),
        sa.Column("blind", sa.Boolean(), nullable=False),
        sa.Column("external_ai", sa.Boolean(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("payload_encrypted", sa.Text(), nullable=False),
    )
    op.create_index("ix_screening_runs_organization_id", "screening_runs", ["organization_id"])
    op.create_index("ix_screening_runs_created_by", "screening_runs", ["created_by"])
    op.create_index("ix_screening_runs_expires_at", "screening_runs", ["expires_at"])
    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.String(length=32), primary_key=True),
        sa.Column("organization_id", sa.String(length=128), nullable=False),
        sa.Column("actor_sub", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_audit_events_organization_id", "audit_events", ["organization_id"])
    op.create_index("ix_audit_events_actor_sub", "audit_events", ["actor_sub"])
    op.create_index("ix_audit_events_event_type", "audit_events", ["event_type"])
    op.create_index("ix_audit_events_run_id", "audit_events", ["run_id"])
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_occurred_at", table_name="audit_events")
    op.drop_index("ix_audit_events_run_id", table_name="audit_events")
    op.drop_index("ix_audit_events_event_type", table_name="audit_events")
    op.drop_index("ix_audit_events_actor_sub", table_name="audit_events")
    op.drop_index("ix_audit_events_organization_id", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_screening_runs_expires_at", table_name="screening_runs")
    op.drop_index("ix_screening_runs_created_by", table_name="screening_runs")
    op.drop_index("ix_screening_runs_organization_id", table_name="screening_runs")
    op.drop_table("screening_runs")
