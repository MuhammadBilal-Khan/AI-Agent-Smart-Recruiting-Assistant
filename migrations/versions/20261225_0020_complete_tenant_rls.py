"""Isolate every remaining tenant table and grant the writes the app performs.

Revision ID: 20261225_0020
Revises: 20261223_0019
"""

from alembic import op


revision = "20261225_0020"
down_revision = "20261223_0019"
branch_labels = None
depends_on = None


# Tables created without row-level security, and the writes the runtime role needs.
UNPROTECTED_TABLES = {
    "interviews": "INSERT, UPDATE, DELETE",
    "interview_feedback": "INSERT, DELETE",
    "recruiting_tasks": "INSERT, UPDATE, DELETE",
    "offers": "INSERT, UPDATE, DELETE",
    "background_jobs": "INSERT, UPDATE",
    "external_applications": "INSERT",
    "pilot_feedback": "INSERT, UPDATE",
    "automation_rules": "INSERT",
    "candidate_communications": "INSERT, DELETE",
    "integration_connectors": "INSERT, UPDATE",
    "integration_sync_runs": "INSERT, UPDATE",
}
# Tables that already had policies but lacked grants for shipped features.
MISSING_GRANTS = {
    "workflow_definitions": "INSERT",
    "tenant_memberships": "UPDATE (role, status)",
    "candidate_documents": "UPDATE (content_encrypted), DELETE",
    "document_skills": "DELETE",
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, privileges in UNPROTECTED_TABLES.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""CREATE POLICY tenant_isolation ON public.{table}
                USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
        )
        op.execute(f"GRANT SELECT, {privileges} ON public.{table} TO recruitrag_app")
    for table, privileges in MISSING_GRANTS.items():
        op.execute(f"GRANT SELECT, {privileges} ON public.{table} TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, privileges in MISSING_GRANTS.items():
        op.execute(f"REVOKE {privileges} ON public.{table} FROM recruitrag_app")
    for table, privileges in UNPROTECTED_TABLES.items():
        op.execute(f"REVOKE {privileges} ON public.{table} FROM recruitrag_app")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
