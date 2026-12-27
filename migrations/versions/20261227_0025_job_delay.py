"""Let health checks see how late background work is, across customers.

Revision ID: 20261227_0025
Revises: 20261226_0024
"""

from alembic import op


revision = "20261227_0025"
down_revision = "20261226_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # Returns one number: no customer, job, or payload is revealed.
    op.execute(
        """CREATE FUNCTION public.oldest_due_job_seconds()
           RETURNS double precision
           LANGUAGE sql
           STABLE
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
               SELECT COALESCE(MAX(EXTRACT(EPOCH FROM statement_timestamp()
                   - CASE WHEN job.status = 'queued' THEN job.available_at ELSE job.lease_until END)), 0)::double precision
               FROM public.background_jobs AS job
               JOIN public.tenants AS tenant ON tenant.tenant_id = job.tenant_id
               WHERE tenant.status = 'active'
                 AND ((job.status = 'queued' AND job.available_at <= statement_timestamp())
                   OR (job.status = 'running' AND job.lease_until <= statement_timestamp()))
           $function$"""
    )
    op.execute("REVOKE ALL ON FUNCTION public.oldest_due_job_seconds() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.oldest_due_job_seconds() TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION public.oldest_due_job_seconds()")
