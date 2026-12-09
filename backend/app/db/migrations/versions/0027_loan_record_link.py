"""loan_records: a link to the canonical loan, and the sap_replica source

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-29

``loan_records.common_loan_id`` points at ``loans`` (nullable, RESTRICT), so the copilot's
servicing record and the SAP loan describe the same canonical loan. The existing ``loan_id``
text column keeps its meaning (the servicer's loan number) and is not a key. ``source`` also
accepts ``sap_replica``: a record built from the replicated SAP tables. Existing rows are
``synthetic`` and have no link.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("loan_records", sa.Column("common_loan_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_loan_records_common_loan_id_loans"),
        "loan_records",
        "loans",
        ["common_loan_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_loan_records_common_loan_id", "loan_records", ["common_loan_id"])
    op.drop_constraint(op.f("ck_loan_records_source"), "loan_records", type_="check")
    op.create_check_constraint(
        op.f("ck_loan_records_source"),
        "loan_records",
        "source IN ('synthetic', 'sap_replica')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM loan_records WHERE source = 'sap_replica'")
    op.drop_constraint(op.f("ck_loan_records_source"), "loan_records", type_="check")
    op.create_check_constraint(
        op.f("ck_loan_records_source"), "loan_records", "source IN ('synthetic')"
    )
    op.drop_index("ix_loan_records_common_loan_id", table_name="loan_records")
    op.drop_constraint(
        op.f("fk_loan_records_common_loan_id_loans"), "loan_records", type_="foreignkey"
    )
    op.drop_column("loan_records", "common_loan_id")
