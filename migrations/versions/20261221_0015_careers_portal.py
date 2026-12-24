"""Add public job publishing and candidate application data.

Revision ID: 20261221_0015
Revises: 20261221_0014
"""

from alembic import op
import sqlalchemy as sa


revision = "20261221_0015"
down_revision = "20261221_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "requisitions",
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "requisitions",
        sa.Column("employment_type", sa.String(length=32), nullable=False, server_default="full_time"),
    )
    op.add_column("requisitions", sa.Column("public_slug", sa.String(length=140), nullable=True))
    op.add_column("requisitions", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_requisition_tenant_public_slug",
        "requisitions",
        ["tenant_id", "public_slug"],
        unique=True,
        sqlite_where=sa.text("public_slug IS NOT NULL"),
        postgresql_where=sa.text("public_slug IS NOT NULL"),
    )
    op.add_column("candidate_records", sa.Column("identity_key_hash", sa.String(length=64), nullable=True))
    op.create_index(
        "uq_candidate_records_tenant_identity_hash",
        "candidate_records",
        ["tenant_id", "identity_key_hash"],
        unique=True,
        sqlite_where=sa.text("identity_key_hash IS NOT NULL"),
        postgresql_where=sa.text("identity_key_hash IS NOT NULL"),
    )
    op.add_column("applications", sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("applications", sa.Column("privacy_notice_version", sa.String(length=32), nullable=True))

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("GRANT UPDATE (description, employment_type, public_slug, published_at, updated_at) ON public.requisitions TO recruitrag_app")
        op.execute(
            "GRANT UPDATE (identity_encrypted, identity_key_hash, deleted_at) "
            "ON public.candidate_records TO recruitrag_app"
        )
        for table_name in ("candidate_documents", "document_skills"):
            op.execute(f'ALTER TABLE public."{table_name}" ENABLE ROW LEVEL SECURITY')
            op.execute(
                f'''CREATE POLICY tenant_isolation ON public."{table_name}"
                    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))'''
            )
            op.execute(f'GRANT SELECT, INSERT ON public."{table_name}" TO recruitrag_app')


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "REVOKE UPDATE (identity_encrypted, identity_key_hash, deleted_at) "
            "ON public.candidate_records FROM recruitrag_app"
        )
        for table_name in ("document_skills", "candidate_documents"):
            op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON public."{table_name}"')
            op.execute(f'ALTER TABLE public."{table_name}" DISABLE ROW LEVEL SECURITY')
        op.execute("REVOKE UPDATE (description, employment_type, public_slug, published_at, updated_at) ON public.requisitions FROM recruitrag_app")
        for table_name in ("candidate_documents", "document_skills"):
            op.execute(f'REVOKE SELECT, INSERT ON public."{table_name}" FROM recruitrag_app')
    op.drop_column("applications", "privacy_notice_version")
    op.drop_column("applications", "consent_at")
    op.drop_index("uq_candidate_records_tenant_identity_hash", table_name="candidate_records")
    op.drop_column("candidate_records", "identity_key_hash")
    op.drop_index("uq_requisition_tenant_public_slug", table_name="requisitions")
    op.drop_column("requisitions", "published_at")
    op.drop_column("requisitions", "public_slug")
    op.drop_column("requisitions", "employment_type")
    op.drop_column("requisitions", "description")
