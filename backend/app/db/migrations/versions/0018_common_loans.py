"""common layer, part 2: loans, loan_parties, loan_source_links, loan_financial_snapshots,
case_loans, case_participants

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-29

``loans`` is the canonical loan identity; SAP's loan and the copilot's ``loan_records`` connect to
it through ``loan_source_links`` and neither replaces the other. A loan can have many cases over
time and a case several loans, so cases connect through ``case_loans`` (and their people through
``case_participants``) instead of a one-to-one column.

Beyond the comparison doc: ``loans`` itself (its ER diagram uses it but never lists it),
``loan_source_links.sarchiv`` (``vdarl``'s key has four parts, and the SAP key must be whole or
absent), ``case_participants.position`` (keeps the order of the old ``borrower_names`` list), and
unique rules: one current primary party per loan, one primary loan and one primary participant per
case, one link per source record. Money is ``NUMERIC(14,2)`` with a currency code. Links to loans
and parties are RESTRICT; links from a case are CASCADE, like the case's other children.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEY_IS_OBJECT = "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'"
DATES_IN_ORDER = "effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from"


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at(name: str = "created_at") -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _enum(table: str, name: str, *values: str) -> sa.Enum:
    # Named explicitly: this migration cannot rely on the naming convention (see env.py).
    return sa.Enum(
        *values,
        name=op.f(f"ck_{table}_{name}"),
        native_enum=False,
        create_constraint=True,
        length=32,
    )


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete=ondelete,
    )


def upgrade() -> None:
    op.create_table(
        "loans",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("display_ref", sa.String(length=64), nullable=True),
        _created_at(),
        _created_at("updated_at"),
        _fk("loans", "tenant_id", "tenants", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loans")),
    )
    op.create_index("ix_loans_tenant_id", "loans", ["tenant_id"])

    op.create_table(
        "loan_parties",
        _id(),
        sa.Column("loan_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column(
            "relationship_type",
            _enum(
                "loan_parties",
                "relationship_type",
                "borrower",
                "co_borrower",
                "guarantor",
                "payee",
                "other",
            ),
            nullable=False,
        ),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            DATES_IN_ORDER, name=op.f("ck_loan_parties_effective_to_not_before_effective_from")
        ),
        _fk("loan_parties", "loan_id", "loans", "RESTRICT"),
        _fk("loan_parties", "party_id", "parties", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loan_parties")),
        sa.UniqueConstraint(
            "loan_id",
            "party_id",
            "relationship_type",
            "effective_from",
            name="uq_loan_parties_relationship",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "uq_loan_parties_one_current_primary",
        "loan_parties",
        ["loan_id"],
        unique=True,
        postgresql_where=sa.text("is_primary AND effective_to IS NULL"),
    )
    op.create_index("ix_loan_parties_party_id", "loan_parties", ["party_id"])

    op.create_table(
        "loan_source_links",
        _id(),
        sa.Column("loan_id", sa.Uuid(), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_record_key", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sap_client", sa.String(length=3), nullable=True),
        sa.Column("company_code", sa.String(length=4), nullable=True),
        sa.Column("sarchiv", sa.String(length=1), nullable=True),
        sa.Column("sap_loan_number", sa.String(length=13), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            KEY_IS_OBJECT, name=op.f("ck_loan_source_links_source_record_key_is_object")
        ),
        sa.CheckConstraint(
            "(sap_client IS NULL AND company_code IS NULL AND sarchiv IS NULL "
            "AND sap_loan_number IS NULL) OR (sap_client IS NOT NULL AND company_code IS NOT NULL "
            "AND sarchiv IS NOT NULL AND sap_loan_number IS NOT NULL)",
            name=op.f("ck_loan_source_links_sap_key_is_complete_or_absent"),
        ),
        _fk("loan_source_links", "loan_id", "loans", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loan_source_links")),
        sa.UniqueConstraint(
            "source_system", "source_table", "source_record_key", name="uq_loan_source_links_source"
        ),
    )
    op.create_index("ix_loan_source_links_loan_id", "loan_source_links", ["loan_id"])
    op.create_index(
        "uq_loan_source_links_sap_identity",
        "loan_source_links",
        [
            "source_system",
            "source_table",
            "sap_client",
            "company_code",
            "sarchiv",
            "sap_loan_number",
        ],
        unique=True,
        postgresql_where=sa.text("sap_loan_number IS NOT NULL"),
    )

    op.create_table(
        "loan_financial_snapshots",
        _id(),
        sa.Column("loan_id", sa.Uuid(), nullable=False),
        sa.Column(
            "financial_type",
            _enum(
                "loan_financial_snapshots",
                "financial_type",
                "original_amount",
                "commitment_amount",
                "current_loan_amount",
                "outstanding_principal",
                "scheduled_payment",
                "arrears_amount",
            ),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_record_key", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "verification_status",
            _enum(
                "loan_financial_snapshots",
                "verification_status",
                "pending",
                "verified",
                "disputed",
            ),
            server_default="pending",
            nullable=False,
        ),
        _created_at(),
        sa.CheckConstraint(
            "currency_code ~ '^[A-Z]{3}$'",
            name=op.f("ck_loan_financial_snapshots_currency_code_format"),
        ),
        sa.CheckConstraint(
            KEY_IS_OBJECT, name=op.f("ck_loan_financial_snapshots_source_record_key_is_object")
        ),
        _fk("loan_financial_snapshots", "loan_id", "loans", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loan_financial_snapshots")),
        sa.UniqueConstraint(
            "loan_id",
            "financial_type",
            "as_of_date",
            "source_system",
            "source_table",
            name="uq_loan_financial_snapshots_figure",
        ),
    )
    op.create_index(
        "ix_loan_financial_snapshots_loan_id_as_of_date",
        "loan_financial_snapshots",
        ["loan_id", "as_of_date"],
    )

    op.create_table(
        "case_loans",
        _id(),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("loan_id", sa.Uuid(), nullable=False),
        sa.Column(
            "relationship_type",
            _enum("case_loans", "relationship_type", "primary", "related"),
            server_default="primary",
            nullable=False,
        ),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            DATES_IN_ORDER, name=op.f("ck_case_loans_effective_to_not_before_effective_from")
        ),
        _fk("case_loans", "case_id", "cases", "CASCADE"),
        _fk("case_loans", "loan_id", "loans", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_loans")),
        sa.UniqueConstraint(
            "case_id", "loan_id", "relationship_type", name="uq_case_loans_relationship"
        ),
    )
    op.create_index(
        "uq_case_loans_one_primary",
        "case_loans",
        ["case_id"],
        unique=True,
        postgresql_where=sa.text("relationship_type = 'primary'"),
    )
    op.create_index("ix_case_loans_loan_id", "case_loans", ["loan_id"])

    op.create_table(
        "case_participants",
        _id(),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column(
            "participant_role",
            _enum("case_participants", "participant_role", "borrower", "co_borrower", "guarantor"),
            server_default="borrower",
            nullable=False,
        ),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_case_participants_position_non_negative")
        ),
        _fk("case_participants", "case_id", "cases", "CASCADE"),
        _fk("case_participants", "party_id", "parties", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_participants")),
        sa.UniqueConstraint(
            "case_id", "party_id", "participant_role", name="uq_case_participants_role"
        ),
        sa.UniqueConstraint("case_id", "position", name="uq_case_participants_position"),
    )
    op.create_index(
        "uq_case_participants_one_primary",
        "case_participants",
        ["case_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )
    op.create_index("ix_case_participants_party_id", "case_participants", ["party_id"])


def downgrade() -> None:
    op.drop_index("ix_case_participants_party_id", table_name="case_participants")
    op.drop_index("uq_case_participants_one_primary", table_name="case_participants")
    op.drop_table("case_participants")
    op.drop_index("ix_case_loans_loan_id", table_name="case_loans")
    op.drop_index("uq_case_loans_one_primary", table_name="case_loans")
    op.drop_table("case_loans")
    op.drop_index(
        "ix_loan_financial_snapshots_loan_id_as_of_date", table_name="loan_financial_snapshots"
    )
    op.drop_table("loan_financial_snapshots")
    op.drop_index("uq_loan_source_links_sap_identity", table_name="loan_source_links")
    op.drop_index("ix_loan_source_links_loan_id", table_name="loan_source_links")
    op.drop_table("loan_source_links")
    op.drop_index("ix_loan_parties_party_id", table_name="loan_parties")
    op.drop_index("uq_loan_parties_one_current_primary", table_name="loan_parties")
    op.drop_table("loan_parties")
    op.drop_index("ix_loans_tenant_id", table_name="loans")
    op.drop_table("loans")
