"""indexes on the foreign keys that had none

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-29

A foreign key column with no index makes every cascade from its parent (deleting a case, a
document, a flag) scan the child table, and makes "everything for this case" slow. Sixteen such
columns get an index; the columns that only say who did something (``created_by``, ``updated_by``,
``decided_by`` ... pointing at ``users``) stay unindexed on purpose: users are never deleted and
nobody filters by them. ``tests/db/test_foreign_key_indexes.py`` keeps it that way.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = (
    ("analysis_runs", "job_id"),
    ("calculations", "case_id"),
    ("credit_inquiries", "document_id"),
    ("credit_inquiries", "case_id"),
    ("credit_inquiries", "matched_tradeline_id"),
    ("credit_scores", "case_id"),
    ("credit_scores", "document_id"),
    ("findings", "flag_id"),
    ("hardship_profiles", "document_id"),
    ("income_components", "calculation_id"),
    ("obligations", "case_id"),
    ("reconciliation_results", "calculation_id"),
    ("sign_offs", "case_id"),
    ("tradelines", "case_id"),
    ("tradelines", "document_id"),
    ("transactions", "payroll_match_field_id"),
)


def upgrade() -> None:
    for table, column in INDEXES:
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    for table, column in reversed(INDEXES):
        op.drop_index(f"ix_{table}_{column}", table_name=table)
