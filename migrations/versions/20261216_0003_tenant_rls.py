"""Enforce transaction-scoped tenant isolation in PostgreSQL.

Revision ID: 20261216_0003
Revises: 20261216_0002
"""

from alembic import op


revision = "20261216_0003"
down_revision = "20261216_0002"
branch_labels = None
depends_on = None


TENANT_TABLES = (
    "tenants",
    "tenant_memberships",
    "workflow_definitions",
    "requisitions",
    "candidate_records",
    "applications",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name in TENANT_TABLES:
        op.execute(f'ALTER TABLE public."{table_name}" ENABLE ROW LEVEL SECURITY')
        op.execute(
            f'''CREATE POLICY tenant_isolation ON public."{table_name}"
                USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))'''
        )

    op.execute("ALTER TABLE public.user_identities ENABLE ROW LEVEL SECURITY")
    op.execute(
        """CREATE POLICY identity_membership_isolation ON public.user_identities
           USING (EXISTS (
               SELECT 1 FROM public.tenant_memberships AS membership
               WHERE membership.user_id = user_identities.user_id
                 AND membership.tenant_id = NULLIF(current_setting('app.current_tenant', true), '')
           ))
           WITH CHECK (EXISTS (
               SELECT 1 FROM public.tenant_memberships AS membership
               WHERE membership.user_id = user_identities.user_id
                 AND membership.tenant_id = NULLIF(current_setting('app.current_tenant', true), '')
           ))"""
    )

    for table_name in ("screening_runs", "audit_events"):
        op.execute(f'ALTER TABLE public."{table_name}" ENABLE ROW LEVEL SECURITY')
        op.execute(
            f'''CREATE POLICY tenant_isolation ON public."{table_name}"
                USING (organization_id = NULLIF(current_setting('app.current_tenant', true), ''))
                WITH CHECK (organization_id = NULLIF(current_setting('app.current_tenant', true), ''))'''
        )

    # The retention service can execute this narrow function without broad
    # cross-tenant table access. Its owner must be a migration/table-owner role.
    op.execute(
        """CREATE FUNCTION public.purge_expired_screening_runs()
           RETURNS integer
           LANGUAGE plpgsql
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
           DECLARE removed integer;
           BEGIN
               WITH expired AS (
                   DELETE FROM public.screening_runs
                   WHERE expires_at <= statement_timestamp()
                   RETURNING run_id, organization_id
               )
               INSERT INTO public.audit_events (
                   event_id, organization_id, actor_sub, event_type, run_id, occurred_at, details
               )
               SELECT md5(random()::text || clock_timestamp()::text || expired.run_id),
                      expired.organization_id,
                      'system:retention',
                      'screening.expired',
                      expired.run_id,
                      statement_timestamp(),
                      '{}'::json
               FROM expired;
               GET DIAGNOSTICS removed = ROW_COUNT;
               RETURN removed;
           END;
           $function$"""
    )
    op.execute("REVOKE ALL ON FUNCTION public.purge_expired_screening_runs() FROM PUBLIC")
    op.execute("GRANT SELECT ON public.tenants, public.user_identities, public.tenant_memberships TO recruitrag_app")
    op.execute("GRANT SELECT, INSERT ON public.requisitions TO recruitrag_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.screening_runs TO recruitrag_app")
    op.execute("GRANT SELECT, INSERT ON public.audit_events TO recruitrag_app")
    op.execute(
        """DO $grant$
           BEGIN
               IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'recruitrag_retention') THEN
                   EXECUTE 'GRANT EXECUTE ON FUNCTION public.purge_expired_screening_runs() TO recruitrag_retention';
               END IF;
           END;
           $grant$"""
    )

    op.execute(
        """CREATE FUNCTION public.create_tenant(
               p_tenant_id text, p_slug text, p_display_name text
           ) RETURNS void
           LANGUAGE plpgsql
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
           BEGIN
               INSERT INTO public.tenants (tenant_id, slug, display_name, status, created_at)
               VALUES (p_tenant_id, p_slug, p_display_name, 'active', statement_timestamp());
               INSERT INTO public.audit_events (
                   event_id, organization_id, actor_sub, event_type, run_id, occurred_at, details
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || p_tenant_id),
                   p_tenant_id, session_user, 'tenant.created', NULL, statement_timestamp(),
                   json_build_object('slug', p_slug)
               );
           END;
           $function$"""
    )
    op.execute(
        """CREATE FUNCTION public.grant_tenant_membership(
               p_membership_id text,
               p_user_id text,
               p_issuer text,
               p_subject text,
               p_email text,
               p_tenant_id text,
               p_role text
           ) RETURNS void
           LANGUAGE plpgsql
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
           DECLARE resolved_user_id text;
           BEGIN
               IF p_role NOT IN ('admin', 'recruiter', 'hiring_manager', 'interviewer', 'viewer') THEN
                   RAISE EXCEPTION 'Invalid tenant role' USING ERRCODE = '22023';
               END IF;
               IF NOT EXISTS (
                   SELECT 1 FROM public.tenants WHERE tenant_id = p_tenant_id AND status = 'active'
               ) THEN
                   RAISE EXCEPTION 'Tenant is not active' USING ERRCODE = '23503';
               END IF;
               INSERT INTO public.user_identities (user_id, issuer, subject, email, created_at)
               VALUES (p_user_id, p_issuer, p_subject, p_email, statement_timestamp())
               ON CONFLICT (issuer, subject) DO UPDATE SET email = EXCLUDED.email
               RETURNING user_id INTO resolved_user_id;
               INSERT INTO public.tenant_memberships (
                   membership_id, tenant_id, user_id, role, status, created_at
               ) VALUES (
                   p_membership_id, p_tenant_id, resolved_user_id, p_role, 'active', statement_timestamp()
               )
               ON CONFLICT (tenant_id, user_id) DO UPDATE
               SET role = EXCLUDED.role, status = 'active';
               INSERT INTO public.audit_events (
                   event_id, organization_id, actor_sub, event_type, run_id, occurred_at, details
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || resolved_user_id),
                   p_tenant_id, session_user, 'tenant.membership_granted', NULL, statement_timestamp(),
                   json_build_object('user_id', resolved_user_id, 'role', p_role)
               );
           END;
           $function$"""
    )
    op.execute("REVOKE ALL ON FUNCTION public.create_tenant(text, text, text) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION public.grant_tenant_membership(text, text, text, text, text, text, text) FROM PUBLIC")
    op.execute(
        """DO $grant$
           BEGIN
               IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'recruitrag_provisioner') THEN
                   EXECUTE 'GRANT EXECUTE ON FUNCTION public.create_tenant(text, text, text) TO recruitrag_provisioner';
                   EXECUTE 'GRANT EXECUTE ON FUNCTION public.grant_tenant_membership(text, text, text, text, text, text, text) TO recruitrag_provisioner';
               END IF;
           END;
           $grant$"""
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP FUNCTION IF EXISTS public.grant_tenant_membership(text, text, text, text, text, text, text)")
    op.execute("DROP FUNCTION IF EXISTS public.create_tenant(text, text, text)")
    op.execute("DROP FUNCTION IF EXISTS public.purge_expired_screening_runs()")
    for table_name in ("screening_runs", "audit_events"):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON public."{table_name}"')
        op.execute(f'ALTER TABLE public."{table_name}" DISABLE ROW LEVEL SECURITY')
    op.execute("DROP POLICY IF EXISTS identity_membership_isolation ON public.user_identities")
    op.execute("ALTER TABLE public.user_identities DISABLE ROW LEVEL SECURITY")
    for table_name in reversed(TENANT_TABLES):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON public."{table_name}"')
        op.execute(f'ALTER TABLE public."{table_name}" DISABLE ROW LEVEL SECURITY')
