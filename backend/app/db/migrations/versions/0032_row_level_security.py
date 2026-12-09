"""Row-Level Security by tenant, and a tenant for each user

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-30

Every table that carries a ``tenant_id`` (``cases``, ``parties``, ``loans`` and the 19 case-scoped
tables of migration 0030) gets one policy, ``tenant_isolation``. A row is visible and writable when

* no tenant is set for the transaction (background jobs, the seed, tests, a user with no tenant), or
* the row belongs to no tenant (everything today), or
* the row's tenant is the transaction's tenant.

The tenant is the transaction setting ``app.tenant_id`` (``current_tenant()`` reads it); the
application sets it per transaction from the user's login token (app/db/tenant.py). ``WITH CHECK``
stops a tenant writing a row for another tenant. RLS is also FORCEd, so a table's owner is subject
to it too; a superuser or a BYPASSRLS role still bypasses it by Postgres's own rule, which the API
reports at startup.

``users.tenant_id`` says which tenant a person belongs to (NULL: none, so they see everything).
Nothing changes for any existing row or user.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "cases",
    "parties",
    "loans",
    "analysis_runs",
    "calculations",
    "case_loans",
    "case_participants",
    "completeness_results",
    "credit_inquiries",
    "credit_scores",
    "document_source_links",
    "documents",
    "flags",
    "hardship_profiles",
    "jobs",
    "loan_records",
    "loan_scenarios",
    "obligations",
    "reconciliation_results",
    "reports",
    "sign_offs",
    "tradelines",
)

FUNCTION = """
CREATE FUNCTION current_tenant() RETURNS uuid
LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$
"""
RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"


def upgrade() -> None:
    op.add_column("users", sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_users_tenant_id_tenants"),
        "users",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
    op.execute(FUNCTION)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({RULE}) WITH CHECK ({RULE})")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION current_tenant()")
    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_constraint(op.f("fk_users_tenant_id_tenants"), "users", type_="foreignkey")
    op.drop_column("users", "tenant_id")
