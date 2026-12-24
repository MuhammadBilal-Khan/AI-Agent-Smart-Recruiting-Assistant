"""Add Stripe subscription, invoice, and webhook state."""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0019"
down_revision = "20261223_0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billing_accounts",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("stripe_customer_id", sa.String(100), nullable=True, unique=True),
        sa.Column("stripe_subscription_id", sa.String(100), nullable=True, unique=True),
        sa.Column("stripe_price_id", sa.String(100), nullable=True),
        sa.Column("subscription_status", sa.String(30), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
    )
    op.create_table(
        "billing_invoices",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("stripe_invoice_id", sa.String(100), primary_key=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("amount_due", sa.Integer(), nullable=False),
        sa.Column("amount_paid", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("hosted_invoice_url", sa.Text(), nullable=True),
        sa.Column("invoice_pdf", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["billing_accounts.tenant_id"], ondelete="CASCADE"),
    )
    op.create_index("ix_billing_invoices_tenant_created", "billing_invoices", ["tenant_id", "created_at"])
    op.create_table(
        "stripe_webhook_events",
        sa.Column("tenant_id", sa.String(36), primary_key=True),
        sa.Column("event_id", sa.String(100), primary_key=True),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
    )

    if op.get_bind().dialect.name != "postgresql":
        return
    for table in ("billing_accounts", "billing_invoices", "stripe_webhook_events"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""CREATE POLICY tenant_isolation ON public.{table}
                USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in ("stripe_webhook_events", "billing_invoices", "billing_accounts"):
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}")
            op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
    op.drop_table("stripe_webhook_events")
    op.drop_index("ix_billing_invoices_tenant_created", table_name="billing_invoices")
    op.drop_table("billing_invoices")
    op.drop_table("billing_accounts")
