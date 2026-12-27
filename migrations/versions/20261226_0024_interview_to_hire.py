"""Add interviewer scorecards, online offers, addressed messages, and worker discovery.

Revision ID: 20261226_0024
Revises: 20261226_0023
"""

from alembic import op
import sqlalchemy as sa


revision = "20261226_0024"
down_revision = "20261226_0023"
branch_labels = None
depends_on = None

COLUMNS = {
    "autopilot_settings": [
        sa.Column("interviewer_email", sa.String(320), nullable=False, server_default=""),
        sa.Column("meeting_link", sa.String(500), nullable=False, server_default=""),
    ],
    "interviews": [
        sa.Column("interviewer_email", sa.String(320), nullable=True),
        sa.Column("meeting_link", sa.String(500), nullable=True),
        sa.Column("scorecard_token_hash", sa.String(64), nullable=True),
    ],
    "interview_feedback": [sa.Column("recommendation", sa.String(10), nullable=True)],
    "offers": [
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    ],
    "candidate_communications": [
        sa.Column("recipient_encrypted", sa.Text(), nullable=True),
        sa.Column("interview_id", sa.String(36), nullable=True),
    ],
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        for column in columns:
            op.add_column(table, column.copy())
    op.create_index("ix_interviews_scorecard_token_hash", "interviews", ["scorecard_token_hash"], unique=True)
    op.create_index("ix_offers_token_hash", "offers", ["token_hash"], unique=True)
    if op.get_bind().dialect.name != "postgresql":
        return
    # The worker must learn which customers have work without reading across them.
    # This returns tenant identifiers only; every job is still claimed under RLS.
    op.execute(
        """CREATE FUNCTION public.tenants_with_due_jobs()
           RETURNS SETOF text
           LANGUAGE sql
           STABLE
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
               SELECT DISTINCT job.tenant_id::text
               FROM public.background_jobs AS job
               JOIN public.tenants AS tenant ON tenant.tenant_id = job.tenant_id
               WHERE tenant.status = 'active'
                 AND ((job.status = 'queued' AND job.available_at <= statement_timestamp())
                   OR (job.status = 'running' AND job.lease_until <= statement_timestamp()))
           $function$"""
    )
    op.execute("REVOKE ALL ON FUNCTION public.tenants_with_due_jobs() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.tenants_with_due_jobs() TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION public.tenants_with_due_jobs()")
    op.drop_index("ix_offers_token_hash", table_name="offers")
    op.drop_index("ix_interviews_scorecard_token_hash", table_name="interviews")
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for column in reversed(columns):
                batch.drop_column(column.name)
