"""Track external application references for repeatable imports."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0012"
down_revision = "20261220_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("external_applications",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("provider", sa.String(100), primary_key=True),
        sa.Column("external_id", sa.String(200), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.application_id"],
                                ondelete="CASCADE", name="fk_external_tenant_application"))


def downgrade() -> None:
    op.drop_table("external_applications")
