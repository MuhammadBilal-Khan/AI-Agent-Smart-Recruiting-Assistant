"""Add auditable candidate communication drafts."""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0017"
down_revision = "20261222_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "candidate_communications",
        sa.Column("communication_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("body_encrypted", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["applications.tenant_id", "applications.application_id"],
            ondelete="CASCADE",
            name="fk_communication_tenant_application",
        ),
    )
    op.create_index("ix_candidate_communications_tenant_id", "candidate_communications", ["tenant_id"])
    op.create_index("ix_candidate_communications_application_id", "candidate_communications", ["application_id"])


def downgrade() -> None:
    op.drop_index("ix_candidate_communications_application_id", table_name="candidate_communications")
    op.drop_index("ix_candidate_communications_tenant_id", table_name="candidate_communications")
    op.drop_table("candidate_communications")
