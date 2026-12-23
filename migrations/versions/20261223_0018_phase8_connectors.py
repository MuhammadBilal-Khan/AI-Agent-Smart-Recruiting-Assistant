"""Add integration connector lifecycle and reconciliation sync runs."""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0018"
down_revision = "20261223_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "integration_connectors",
        sa.Column("connector_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("external_account", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("sync_cursor", sa.String(200), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "provider", "external_account", name="uq_connector_tenant_provider_account"),
    )
    op.create_index("ix_integration_connectors_tenant_id", "integration_connectors", ["tenant_id"])
    op.create_table(
        "integration_sync_runs",
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("connector_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reconciled_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("imported_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("exported_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["connector_id"], ["integration_connectors.connector_id"],
                                ondelete="CASCADE", name="fk_sync_connector"),
    )
    op.create_index("ix_integration_sync_runs_tenant_id", "integration_sync_runs", ["tenant_id"])
    op.create_index("ix_integration_sync_runs_connector_id", "integration_sync_runs", ["connector_id"])


def downgrade() -> None:
    op.drop_index("ix_integration_sync_runs_connector_id", table_name="integration_sync_runs")
    op.drop_index("ix_integration_sync_runs_tenant_id", table_name="integration_sync_runs")
    op.drop_table("integration_sync_runs")
    op.drop_index("ix_integration_connectors_tenant_id", table_name="integration_connectors")
    op.drop_table("integration_connectors")
