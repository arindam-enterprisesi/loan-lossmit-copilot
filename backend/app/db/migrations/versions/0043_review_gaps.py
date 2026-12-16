"""personal loan review gaps: notes a person records on a file, the reason for a staff correction,
three new statuses, and the foreign key indexes 0042 left out

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULE = "current_tenant() IS NULL OR tenant_id IS NULL OR tenant_id = current_tenant()"
CASE_STATUSES = (
    "open",
    "draft",
    "submitted",
    "checking_documents",
    "with_our_team",
    "more_information_needed",
    "waiting_for_response",
    "outcome_recorded",
)
CHECK_KINDS = ("employer", "sanctions_aml", "existing_exposure")
PROPOSAL_STATUSES = ("sent", "accepted", "not_accepted", "withdrawn")
INDEXES = (
    ("loan_term_proposals", "evaluation_id"),
    ("application_outcomes", "report_id"),
    ("application_outcomes", "evaluation_id"),
    ("application_outcomes", "proposal_id"),
    ("loan_match_requests", "account_id"),
    ("documents", "replaced_by"),
)


def _check(table: str, name: str, values: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS ck_{table}_{name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_{name} CHECK ({name} IN ({listed}))")


def _allowed(extra: bool) -> None:
    add = (lambda *v: v) if extra else (lambda *v: ())
    _check("cases", "status", CASE_STATUSES + add("withdrawn"))
    _check("verification_checks", "kind", CHECK_KINDS + add("other_income"))
    _check("loan_term_proposals", "status", PROPOSAL_STATUSES + add("expired"))


def upgrade() -> None:
    op.create_table(
        "file_notes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "looked_at",
                "condition_met",
                "paid_off",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("item_key", sa.String(length=120), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("applies", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("monthly_payment", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency_code", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "currency_code ~ '^[A-Z]{3}$'", name=op.f("ck_file_notes_currency_code_format")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_file_notes_case_id_cases"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["users.id"], name=op.f("fk_file_notes_recorded_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_file_notes_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_notes")),
    )
    op.create_index(op.f("ix_file_notes_case_id"), "file_notes", ["case_id"])
    op.create_index(op.f("ix_file_notes_tenant_id"), "file_notes", ["tenant_id"])
    op.execute(
        "CREATE TRIGGER file_notes_set_tenant BEFORE INSERT ON file_notes "
        "FOR EACH ROW EXECUTE FUNCTION set_tenant_from_case()"
    )
    op.execute("ALTER TABLE file_notes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE file_notes FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON file_notes USING ({RULE}) WITH CHECK ({RULE})")

    op.add_column("application_versions", sa.Column("reason", sa.Text(), nullable=True))
    for table, column in INDEXES:
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column])
    _allowed(True)


def downgrade() -> None:
    op.execute("UPDATE cases SET status = 'with_our_team' WHERE status = 'withdrawn'")
    op.execute("UPDATE loan_term_proposals SET status = 'withdrawn' WHERE status = 'expired'")
    op.execute("DELETE FROM verification_checks WHERE kind = 'other_income'")
    _allowed(False)
    for table, column in INDEXES:
        op.drop_index(op.f(f"ix_{table}_{column}"), table_name=table)
    op.drop_column("application_versions", "reason")
    op.drop_table("file_notes")
