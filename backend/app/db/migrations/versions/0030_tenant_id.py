"""tenant_id on every case-scoped table, filled from the case

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-29

``cases.tenant_id`` was a bare uuid reserved for later. It is now a real foreign key to
``tenants``, and every table with a ``case_id`` carries the same ``tenant_id`` (nullable, indexed,
foreign key, RESTRICT), so Row-Level Security can be written against the row itself without a
join. Existing rows are backfilled from their case (all NULL today: nothing has a tenant yet).

A trigger on each table fills ``tenant_id`` from the case when a row is inserted without one, so no
service had to change. The tenant is set when the case is created; moving a case to another
tenant later would need its rows moved with it. ``audit_events`` is left out: it is append-only
(its own trigger refuses UPDATE) and its tenant follows from its case. Tables that reach a case
only through a parent (pages, lines, fields, findings ...) are scoped through that parent.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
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
CREATE FUNCTION set_tenant_from_case() RETURNS trigger AS $$
BEGIN
    IF NEW.tenant_id IS NULL AND NEW.case_id IS NOT NULL THEN
        SELECT tenant_id INTO NEW.tenant_id FROM cases WHERE id = NEW.case_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    op.create_foreign_key(
        op.f("fk_cases_tenant_id_tenants"),
        "cases",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_cases_tenant_id", "cases", ["tenant_id"])
    op.execute(FUNCTION)
    for table in TABLES:
        op.add_column(table, sa.Column("tenant_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_tenant_id_tenants"),
            table,
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.execute(
            f"UPDATE {table} t SET tenant_id = c.tenant_id FROM cases c "
            "WHERE c.id = t.case_id AND c.tenant_id IS NOT NULL"
        )
        op.execute(
            f"CREATE TRIGGER {table}_set_tenant BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER {table}_set_tenant ON {table}")
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_constraint(op.f(f"fk_{table}_tenant_id_tenants"), table, type_="foreignkey")
        op.drop_column(table, "tenant_id")
    op.execute("DROP FUNCTION set_tenant_from_case()")
    op.drop_index("ix_cases_tenant_id", table_name="cases")
    op.drop_constraint(op.f("fk_cases_tenant_id_tenants"), "cases", type_="foreignkey")
