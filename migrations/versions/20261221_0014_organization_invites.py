"""Add organization discovery, membership invitations, and scoped RLS.

Revision ID: 20261221_0014
Revises: 20261220_0013
"""

from alembic import op
import sqlalchemy as sa


revision = "20261221_0014"
down_revision = "20261220_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_invitations",
        sa.Column("invitation_id", sa.String(length=36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=36),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("invited_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_tenant_invitation_token_hash"),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_tenant_invitation_status",
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'recruiter', 'hiring_manager', 'interviewer', 'viewer')",
            name="ck_tenant_invitation_role",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "invited_by"],
            ["tenant_memberships.tenant_id", "tenant_memberships.user_id"],
            name="fk_invitation_tenant_inviter",
        ),
    )
    op.create_index(
        "ix_tenant_invitations_tenant_id",
        "tenant_invitations",
        ["tenant_id"],
    )
    op.create_index(
        "uq_tenant_invitation_pending_email",
        "tenant_invitations",
        ["tenant_id", "email"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        sqlite_where=sa.text("status = 'pending'"),
    )

    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute('ALTER TABLE public.tenant_invitations ENABLE ROW LEVEL SECURITY')
    op.execute(
        """CREATE POLICY tenant_isolation ON public.tenant_invitations
           USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))
           WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), ''))"""
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.tenant_invitations TO recruitrag_app"
    )

    op.execute(
        """CREATE FUNCTION public.list_user_organizations(p_issuer text, p_subject text)
           RETURNS TABLE (tenant_id text, slug text, display_name text, role text)
           LANGUAGE sql
           STABLE
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
               SELECT tenant.tenant_id, tenant.slug, tenant.display_name, membership.role
               FROM public.user_identities AS identity
               JOIN public.tenant_memberships AS membership
                 ON membership.user_id = identity.user_id
               JOIN public.tenants AS tenant
                 ON tenant.tenant_id = membership.tenant_id
               WHERE identity.issuer = p_issuer
                 AND identity.subject = p_subject
                 AND membership.status = 'active'
                 AND tenant.status = 'active'
               ORDER BY tenant.display_name, tenant.tenant_id
           $function$"""
    )
    op.execute(
        """CREATE FUNCTION public.create_organization_for_identity(
               p_tenant_id text, p_slug text, p_display_name text,
               p_issuer text, p_subject text, p_email text
           ) RETURNS TABLE (tenant_id text, slug text, display_name text, role text)
           LANGUAGE plpgsql
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
           DECLARE
               resolved_user_id text;
               v_created_at timestamptz := statement_timestamp();
           BEGIN
               INSERT INTO public.tenants (tenant_id, slug, display_name, status, created_at)
               VALUES (p_tenant_id, p_slug, p_display_name, 'active', v_created_at);

               INSERT INTO public.user_identities (user_id, issuer, subject, email, created_at)
               VALUES (md5(random()::text || clock_timestamp()::text || p_subject),
                       p_issuer, p_subject, p_email, v_created_at)
               ON CONFLICT (issuer, subject) DO UPDATE SET email = EXCLUDED.email
               RETURNING user_id INTO resolved_user_id;

               INSERT INTO public.tenant_memberships (
                   membership_id, tenant_id, user_id, role, status, created_at
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || resolved_user_id),
                   p_tenant_id, resolved_user_id, 'admin', 'active', v_created_at
               );

               INSERT INTO public.audit_events (
                   event_id, organization_id, actor_sub, event_type, run_id, occurred_at, details
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || p_tenant_id),
                   p_tenant_id, p_subject, 'tenant.organization_created', NULL, v_created_at,
                   json_build_object('tenant_id', p_tenant_id, 'slug', p_slug)
               );

               RETURN QUERY SELECT p_tenant_id, p_slug, p_display_name, 'admin'::text;
           END;
           $function$"""
    )
    op.execute(
        """CREATE FUNCTION public.accept_tenant_invitation(
               p_token_hash text, p_issuer text, p_subject text, p_email text
           ) RETURNS TABLE (tenant_id text, display_name text, role text)
           LANGUAGE plpgsql
           SECURITY DEFINER
           SET search_path = pg_catalog, public
           AS $function$
           DECLARE
               invitation public.tenant_invitations%ROWTYPE;
               resolved_user_id text;
               existing_status text;
               v_accepted_at timestamptz := statement_timestamp();
           BEGIN
               SELECT candidate.* INTO invitation
               FROM public.tenant_invitations AS candidate
               JOIN public.tenants AS tenant
                 ON tenant.tenant_id = candidate.tenant_id
               WHERE candidate.token_hash = p_token_hash
                 AND candidate.email = p_email
                 AND candidate.status = 'pending'
                 AND candidate.expires_at > v_accepted_at
                 AND tenant.status = 'active'
               FOR UPDATE OF candidate;
               IF NOT FOUND THEN
                   RAISE EXCEPTION 'Invitation is invalid or expired' USING ERRCODE = '22023';
               END IF;

               INSERT INTO public.user_identities (user_id, issuer, subject, email, created_at)
               VALUES (md5(random()::text || clock_timestamp()::text || p_subject),
                       p_issuer, p_subject, p_email, v_accepted_at)
               ON CONFLICT (issuer, subject) DO UPDATE SET email = EXCLUDED.email
               RETURNING user_id INTO resolved_user_id;

               SELECT membership.status INTO existing_status
               FROM public.tenant_memberships AS membership
               WHERE membership.tenant_id = invitation.tenant_id
                 AND membership.user_id = resolved_user_id
               FOR UPDATE;
               IF existing_status = 'active' THEN
                   RAISE EXCEPTION 'Already an active organization member' USING ERRCODE = '23505';
               END IF;

               INSERT INTO public.tenant_memberships (
                   membership_id, tenant_id, user_id, role, status, created_at
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || resolved_user_id),
                   invitation.tenant_id, resolved_user_id, invitation.role, 'active', v_accepted_at
               )
               ON CONFLICT ON CONSTRAINT uq_membership_tenant_user DO UPDATE
               SET role = EXCLUDED.role, status = 'active';

               UPDATE public.tenant_invitations
               SET status = 'accepted', accepted_at = v_accepted_at
               WHERE tenant_invitations.invitation_id = invitation.invitation_id;

               INSERT INTO public.audit_events (
                   event_id, organization_id, actor_sub, event_type, run_id, occurred_at, details
               ) VALUES (
                   md5(random()::text || clock_timestamp()::text || invitation.invitation_id),
                   invitation.tenant_id, p_subject, 'tenant.invitation_accepted', NULL, v_accepted_at,
                   json_build_object('invitation_id', invitation.invitation_id, 'role', invitation.role)
               );

               RETURN QUERY
               SELECT invitation.tenant_id::text, tenant.display_name::text, invitation.role::text
               FROM public.tenants AS tenant
               WHERE tenant.tenant_id = invitation.tenant_id;
           END;
           $function$"""
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.list_user_organizations(text, text) FROM PUBLIC"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.create_organization_for_identity(text, text, text, text, text, text) FROM PUBLIC"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.accept_tenant_invitation(text, text, text, text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.list_user_organizations(text, text) TO recruitrag_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.create_organization_for_identity(text, text, text, text, text, text) TO recruitrag_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.accept_tenant_invitation(text, text, text, text) TO recruitrag_app"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "DROP FUNCTION IF EXISTS public.accept_tenant_invitation(text, text, text, text)"
        )
        op.execute(
            "DROP FUNCTION IF EXISTS public.create_organization_for_identity(text, text, text, text, text, text)"
        )
        op.execute(
            "DROP FUNCTION IF EXISTS public.list_user_organizations(text, text)"
        )
        op.execute(
            "DROP POLICY IF EXISTS tenant_isolation ON public.tenant_invitations"
        )
        op.execute("ALTER TABLE public.tenant_invitations DISABLE ROW LEVEL SECURITY")
    op.drop_index("uq_tenant_invitation_pending_email", table_name="tenant_invitations")
    op.drop_index("ix_tenant_invitations_tenant_id", table_name="tenant_invitations")
    op.drop_table("tenant_invitations")
