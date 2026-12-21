"""Create candidate document history records."""

from alembic import op
import sqlalchemy as sa

revision = "20261220_0006"
down_revision = "20261217_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "candidate_documents",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("candidate_id", sa.String(36), nullable=False),
        sa.Column("content_encrypted", sa.Text(), nullable=False),
        sa.Column("original_encrypted", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "candidate_id"],
                                ["candidate_records.tenant_id", "candidate_records.candidate_id"],
                                name="fk_document_tenant_candidate", ondelete="CASCADE"),
    )
    op.create_index("ix_candidate_documents_tenant_id", "candidate_documents", ["tenant_id"])
    op.create_index("ix_candidate_documents_candidate_id", "candidate_documents", ["candidate_id"])


def downgrade() -> None:
    op.drop_table("candidate_documents")
