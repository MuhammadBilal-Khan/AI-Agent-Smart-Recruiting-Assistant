"""Add tenant-scoped requisition approval requests.

Revision ID: 20261216_0004
Revises: 20261216_0003
"""

from alembic import op
import sqlalchemy as sa


revision = "20261216_0004"
down_revision = "20261216_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "requisition_approvals",
        sa.Column("approval_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("requisition_id", sa.String(length=36), nullable=False),
        sa.Column("request_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.String(length=36), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(length=36), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "approval_id", name="uq_approval_tenant_approval"),
        sa.UniqueConstraint("tenant_id", "requisition_id", "request_number", name="uq_approval_request_number"),
        sa.CheckConstraint("request_number > 0", name="ck_requisition_approval_request_number"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_requisition_approval_status"),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_by IS NULL AND decided_at IS NULL) OR "
            "(status IN ('approved', 'rejected') AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_requisition_approval_decision_fields",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requisition_id"],
            ["requisitions.tenant_id", "requisitions.requisition_id"],
            ondelete="CASCADE",
            name="fk_approval_tenant_requisition",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requested_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_approval_tenant_requester",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "decided_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_approval_tenant_decider",
        ),
    )
    op.create_index("ix_requisition_approvals_tenant_id", "requisition_approvals", ["tenant_id"])
    op.create_index("ix_requisition_approvals_requisition_id", "requisition_approvals", ["requisition_id"])
    op.create_index("ix_requisition_approvals_status", "requisition_approvals", ["status"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE public.requisition_approvals ENABLE ROW LEVEL SECURITY")
        op.execute(
            """CREATE POLICY tenant_isolation ON public.requisition_approvals
               USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
               WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
        )
        op.execute("GRANT UPDATE (status, updated_at) ON public.requisitions TO recruitrag_app")
        op.execute("GRANT SELECT, INSERT, UPDATE ON public.requisition_approvals TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation ON public.requisition_approvals")
        op.execute("REVOKE UPDATE (status, updated_at) ON public.requisitions FROM recruitrag_app")
    op.drop_index("ix_requisition_approvals_status", table_name="requisition_approvals")
    op.drop_index("ix_requisition_approvals_requisition_id", table_name="requisition_approvals")
    op.drop_index("ix_requisition_approvals_tenant_id", table_name="requisition_approvals")
    op.drop_table("requisition_approvals")
