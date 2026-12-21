"""Grant the application role narrow candidate and application operations.

Revision ID: 20261217_0005
Revises: 20261216_0004
"""

from alembic import op


revision = "20261217_0005"
down_revision = "20261216_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT SELECT, INSERT ON public.candidate_records TO recruitrag_app")
        op.execute("GRANT SELECT, INSERT ON public.applications TO recruitrag_app")
        op.execute("GRANT UPDATE (stage_key, status, updated_at) ON public.applications TO recruitrag_app")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE UPDATE (stage_key, status, updated_at) ON public.applications FROM recruitrag_app")
        op.execute("REVOKE SELECT, INSERT ON public.applications FROM recruitrag_app")
        op.execute("REVOKE SELECT, INSERT ON public.candidate_records FROM recruitrag_app")
