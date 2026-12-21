"""Add the canonical document skill search index."""

from alembic import op
import sqlalchemy as sa

revision = "20261220_0007"
down_revision = "20261220_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_skills",
        sa.Column("document_id", sa.String(36), sa.ForeignKey("candidate_documents.document_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("skill", sa.String(100), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
    )
    op.create_index("ix_document_skills_tenant_skill", "document_skills", ["tenant_id", "skill"])


def downgrade() -> None:
    op.drop_table("document_skills")
