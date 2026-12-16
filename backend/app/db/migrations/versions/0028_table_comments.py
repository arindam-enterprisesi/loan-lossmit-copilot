"""comments that keep the copilot's tables apart from SAP's look-alikes

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-29

Documentation only, no data or structure change. ``transactions`` (bank statement lines read from
borrower documents) is not SAP's loan transaction data (``sap.vdbepp``, ``sap.vdbepi``), and
``review_conditions`` is not SAP's contractual loan conditions (``sap.vzzkoko`` and friends).
The comments show up in any database tool, next to the table.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMENTS = {
    "transactions": (
        "Bank statement lines read from a borrower's uploaded documents, with a"
        " label for each. Not SAP loan transactions: those are sap.vdbepp "
        "(planned) and sap.vdbepi (posted)."
    ),
    "review_conditions": (
        "Conditions found while reviewing a report (missing documents, review "
        "requirements, suggested conditions) and the reviewer's decision on "
        "each. Not SAP's contractual loan conditions: those are sap.vzzkoko, "
        "sap.vzzkopo and sap.vzzkopa."
    ),
}


def upgrade() -> None:
    for table, text in COMMENTS.items():
        op.create_table_comment(table, text)


def downgrade() -> None:
    for table in COMMENTS:
        op.drop_table_comment(table)
