"""rename conditions to review_conditions

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-29

The copilot's ``conditions`` are conditions found while reviewing a report (missing documents,
review requirements, suggested underwriting or recommendation conditions). SAP has contractual
loan conditions (``sap.vzzkoko``, ``vzzkopo``, ``vzzkopa``), which mean something different and are
financially binding. The table is renamed so the two are never confused.

Database only. The API still calls them ``conditions`` (the contract is unchanged); only the table,
its constraints and its index change name. Nothing about the data changes.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD, NEW = "conditions", "review_conditions"
CONSTRAINTS = (
    "pk",
    "fk_{t}_decided_by_users",
    "fk_{t}_report_id_reports",
    "ck_{t}_decision_has_who_and_when",
    "ck_{t}_edit_has_text",
    "ck_{t}_edit_or_reject_has_reason",
    "ck_{t}_priority",
    "ck_{t}_source",
    "ck_{t}_decision",
)


def _name(pattern: str, table: str) -> str:
    return f"pk_{table}" if pattern == "pk" else pattern.format(t=table)


def _rename(old: str, new: str) -> None:
    op.rename_table(old, new)
    for pattern in CONSTRAINTS:
        before, after = _name(pattern, old), _name(pattern, new)
        op.execute(f'ALTER TABLE "{new}" RENAME CONSTRAINT "{before}" TO "{after}"')
    op.execute(f'ALTER INDEX "ix_{old}_report_id" RENAME TO "ix_{new}_report_id"')


def upgrade() -> None:
    _rename(OLD, NEW)


def downgrade() -> None:
    _rename(NEW, OLD)
