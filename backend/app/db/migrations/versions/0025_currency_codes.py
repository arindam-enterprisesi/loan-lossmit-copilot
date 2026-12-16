"""currency_code on every table with money columns

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-29

Money tables had no currency, so a figure could not say what it was in. Each table that holds a
``NUMERIC(14,2)`` money column now has ``currency_code`` (ISO 4217, three capital letters, default
``USD``: the demo and every existing row are US dollars). ``loan_financial_snapshots`` already has
one, and ``calculations.value`` is described by its ``unit``. Existing rows get ``USD``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "budget_lines",
    "income_components",
    "lender_views",
    "loan_records",
    "loan_scenarios",
    "obligations",
    "tradelines",
    "transactions",
)


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("currency_code", sa.String(length=3), server_default="USD", nullable=False),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_currency_code_format"), table, "currency_code ~ '^[A-Z]{3}$'"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_constraint(op.f(f"ck_{table}_currency_code_format"), table, type_="check")
        op.drop_column(table, "currency_code")
