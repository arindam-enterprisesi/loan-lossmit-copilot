"""provenance columns on source-derived and AI-derived records

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-29

Eight tables hold values that came from a document, a model or another system: ``fields``,
``transactions``, ``income_components``, ``obligations``, ``credit_scores``, ``tradelines``,
``credit_inquiries`` and ``loan_records``. Each gains optional columns saying where a record came
from (``source_system``, ``source_table``, ``source_record_key``), whether a person has checked it
(``verified_at`` and ``verified_by``, both or neither: a record that someone looked, not a
decision), how sure the reader was (``confidence_score``, 0 to 1) and which revision of the row it
is (``record_version``, from 1).

Everything is nullable (``record_version`` defaults to 1), so existing rows and services are
untouched; the SAP sync and the review screens fill them as they arrive.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "fields",
    "transactions",
    "income_components",
    "obligations",
    "credit_scores",
    "tradelines",
    "credit_inquiries",
    "loan_records",
)


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("source_system", sa.String(length=64), nullable=True))
        op.add_column(table, sa.Column("source_table", sa.String(length=64), nullable=True))
        op.add_column(
            table,
            sa.Column("source_record_key", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )
        op.add_column(table, sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("verified_by", sa.Uuid(), nullable=True))
        op.add_column(
            table, sa.Column("confidence_score", sa.Numeric(precision=5, scale=4), nullable=True)
        )
        op.add_column(
            table,
            sa.Column("record_version", sa.Integer(), server_default="1", nullable=False),
        )
        op.create_foreign_key(
            op.f(f"fk_{table}_verified_by_users"), table, "users", ["verified_by"], ["id"]
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_confidence_score_in_range"),
            table,
            "confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)",
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_record_version_positive"), table, "record_version >= 1"
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_source_record_key_is_object"),
            table,
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_verified_has_who_and_when"),
            table,
            "(verified_at IS NULL) = (verified_by IS NULL)",
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        for check in (
            "verified_has_who_and_when",
            "source_record_key_is_object",
            "record_version_positive",
            "confidence_score_in_range",
        ):
            op.drop_constraint(op.f(f"ck_{table}_{check}"), table, type_="check")
        op.drop_constraint(op.f(f"fk_{table}_verified_by_users"), table, type_="foreignkey")
        for column in (
            "record_version",
            "confidence_score",
            "verified_by",
            "verified_at",
            "source_record_key",
            "source_table",
            "source_system",
        ):
            op.drop_column(table, column)
