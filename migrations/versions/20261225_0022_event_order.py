"""Record Stripe event times and complete the requisition edit grants.

Revision ID: 20261225_0022
Revises: 20261225_0021
"""

from alembic import op
import sqlalchemy as sa


revision = "20261225_0022"
down_revision = "20261225_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("billing_accounts", sa.Column("subscription_event_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("billing_invoices", sa.Column("event_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT UPDATE (title, department, location) ON public.requisitions TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE UPDATE (title, department, location) ON public.requisitions FROM recruitrag_app")
    op.drop_column("billing_invoices", "event_at")
    op.drop_column("billing_accounts", "subscription_event_at")
