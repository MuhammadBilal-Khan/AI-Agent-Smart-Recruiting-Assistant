"""Add the first tenant-aware recruiting domain tables.

Revision ID: 20261216_0002
Revises: 20261215_0001
"""

from alembic import op
import sqlalchemy as sa


revision = "20261216_0002"
down_revision = "20261215_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("tenant_id", sa.String(length=36), primary_key=True),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
    )
    op.create_table(
        "user_identities",
        sa.Column("user_id", sa.String(length=36), primary_key=True),
        sa.Column("issuer", sa.String(length=500), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("issuer", "subject", name="uq_user_identity_issuer_subject"),
    )

    op.create_table(
        "tenant_memberships",
        sa.Column("membership_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("user_identities.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_membership_tenant_user"),
    )
    op.create_index("ix_tenant_memberships_tenant_id", "tenant_memberships", ["tenant_id"])
    op.create_index("ix_tenant_memberships_user_id", "tenant_memberships", ["user_id"])

    op.create_table(
        "workflow_definitions",
        sa.Column("workflow_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("workflow_key", sa.String(length=100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.UniqueConstraint("tenant_id", "workflow_id", name="uq_workflow_tenant_id"),
        sa.UniqueConstraint("tenant_id", "workflow_key", "version", name="uq_workflow_tenant_key_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_workflow_tenant_creator_membership",
        ),
    )
    op.create_index("ix_workflow_definitions_tenant_id", "workflow_definitions", ["tenant_id"])

    op.create_table(
        "requisitions",
        sa.Column("requisition_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("department", sa.String(length=200), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("workflow_id", sa.String(length=36), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "requisition_id", name="uq_requisition_tenant_requisition"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "workflow_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.workflow_id"],
            name="fk_requisition_tenant_workflow",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_requisition_tenant_creator_membership",
        ),
    )
    op.create_index("ix_requisitions_tenant_id", "requisitions", ["tenant_id"])
    op.create_index("ix_requisitions_status", "requisitions", ["status"])

    op.create_table(
        "candidate_records",
        sa.Column("candidate_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False),
        sa.Column("identity_encrypted", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "candidate_id", name="uq_candidate_tenant_candidate"),
    )
    op.create_index("ix_candidate_records_tenant_id", "candidate_records", ["tenant_id"])

    op.create_table(
        "applications",
        sa.Column("application_id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.String(length=36), nullable=False),
        sa.Column("requisition_id", sa.String(length=36), nullable=False),
        sa.Column("stage_key", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("source", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "application_id", name="uq_application_tenant_application"),
        sa.UniqueConstraint("tenant_id", "candidate_id", "requisition_id", name="uq_application_candidate_requisition"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "candidate_id"],
            ["candidate_records.tenant_id", "candidate_records.candidate_id"],
            ondelete="CASCADE",
            name="fk_application_tenant_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requisition_id"],
            ["requisitions.tenant_id", "requisitions.requisition_id"],
            ondelete="CASCADE",
            name="fk_application_tenant_requisition",
        ),
    )
    op.create_index("ix_applications_tenant_id", "applications", ["tenant_id"])
    op.create_index("ix_applications_requisition_id", "applications", ["requisition_id"])
    op.create_index("ix_applications_status", "applications", ["status"])


def downgrade() -> None:
    op.drop_index("ix_applications_status", table_name="applications")
    op.drop_index("ix_applications_requisition_id", table_name="applications")
    op.drop_index("ix_applications_tenant_id", table_name="applications")
    op.drop_table("applications")
    op.drop_index("ix_candidate_records_tenant_id", table_name="candidate_records")
    op.drop_table("candidate_records")
    op.drop_index("ix_requisitions_status", table_name="requisitions")
    op.drop_index("ix_requisitions_tenant_id", table_name="requisitions")
    op.drop_table("requisitions")
    op.drop_index("ix_workflow_definitions_tenant_id", table_name="workflow_definitions")
    op.drop_table("workflow_definitions")
    op.drop_index("ix_tenant_memberships_user_id", table_name="tenant_memberships")
    op.drop_index("ix_tenant_memberships_tenant_id", table_name="tenant_memberships")
    op.drop_table("tenant_memberships")
    op.drop_table("user_identities")
    op.drop_table("tenants")
