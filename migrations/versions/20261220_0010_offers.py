"""Add offer records."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0010"
down_revision = "20261220_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("offers",
        sa.Column("offer_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("terms_encrypted", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_offer_tenant_application"))
    op.create_index("ix_offers_tenant_id", "offers", ["tenant_id"])
    op.create_index("ix_offers_application_id", "offers", ["application_id"])


def downgrade() -> None:
    op.drop_table("offers")
