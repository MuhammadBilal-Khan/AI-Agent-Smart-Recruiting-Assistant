"""Add interview schedules and scorecard feedback."""

from alembic import op
import sqlalchemy as sa

revision = "20261220_0008"
down_revision = "20261220_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "interviews",
        sa.Column("interview_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("interviewer", sa.String(200), nullable=False),
        sa.Column("criteria", sa.JSON(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_interview_tenant_application"),
    )
    op.create_index("ix_interviews_tenant_id", "interviews", ["tenant_id"])
    op.create_index("ix_interviews_application_id", "interviews", ["application_id"])
    op.create_table(
        "interview_feedback",
        sa.Column("interview_id", sa.String(36), sa.ForeignKey("interviews.interview_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("ratings", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("recorded_by", sa.String(255), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_interview_feedback_tenant_id", "interview_feedback", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("interview_feedback")
    op.drop_table("interviews")
