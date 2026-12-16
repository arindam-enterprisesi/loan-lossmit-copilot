"""common layer, part 3: document_source_links, integration_events, reconciliation_results

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-29

``document_source_links`` ties a document to the SAP record it concerns. ``integration_events``
records each copy between systems; ``event_id`` is unique so a delivery that arrives twice is
processed once. ``reconciliation_results`` stores a difference between an SAP value and a value
the copilot read or calculated, so neither is overwritten: a resolved or rejected difference must
say who reviewed it, when and why (a record that a person looked, not a decision).

Beyond the comparison doc: ``integration_events.error``, and on ``reconciliation_results`` the
columns ``calculation_id`` (so the working of a difference can be shown), ``evidence`` and
``review_reason``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _jsonb(name: str, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=nullable)


def _enum(table: str, name: str, *values: str) -> sa.Enum:
    # Named explicitly: migrations cannot rely on the naming convention (see env.py).
    return sa.Enum(
        *values,
        name=op.f(f"ck_{table}_{name}"),
        native_enum=False,
        create_constraint=True,
        length=32,
    )


def _fk(table: str, column: str, target: str, ondelete: str | None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete=ondelete,
    )


def upgrade() -> None:
    op.create_table(
        "document_source_links",
        _id(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        _jsonb("source_record_key", nullable=False),
        sa.Column("loan_id", sa.Uuid(), nullable=True),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("document_type", sa.String(length=64), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "jsonb_typeof(source_record_key) = 'object'",
            name=op.f("ck_document_source_links_source_record_key_is_object"),
        ),
        _fk("document_source_links", "document_id", "documents", "CASCADE"),
        _fk("document_source_links", "loan_id", "loans", "RESTRICT"),
        _fk("document_source_links", "case_id", "cases", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_source_links")),
        sa.UniqueConstraint(
            "document_id",
            "source_system",
            "source_table",
            "source_record_key",
            name="uq_document_source_links_source",
        ),
    )
    op.create_index(
        "ix_document_source_links_document_id", "document_source_links", ["document_id"]
    )
    op.create_index("ix_document_source_links_loan_id", "document_source_links", ["loan_id"])
    op.create_index("ix_document_source_links_case_id", "document_source_links", ["case_id"])

    op.create_table(
        "integration_events",
        _id(),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("target_system", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        _jsonb("source_record_key"),
        sa.Column(
            "event_type",
            _enum("integration_events", "event_type", "insert", "update", "delete"),
            nullable=False,
        ),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        _jsonb("payload"),
        sa.Column(
            "processing_status",
            _enum(
                "integration_events",
                "processing_status",
                "pending",
                "processing",
                "completed",
                "failed",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _created_at(),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "retry_count >= 0", name=op.f("ck_integration_events_retry_count_non_negative")
        ),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name=op.f("ck_integration_events_source_record_key_is_object"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_events")),
        sa.UniqueConstraint("event_id", name="uq_integration_events_event_id"),
    )
    op.create_index(
        "ix_integration_events_status_created",
        "integration_events",
        ["processing_status", "created_at"],
    )

    op.create_table(
        "reconciliation_results",
        _id(),
        sa.Column("loan_id", sa.Uuid(), nullable=True),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("calculation_id", sa.Uuid(), nullable=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("field_name", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_value", sa.Text(), nullable=True),
        sa.Column("comparison_system", sa.String(length=64), nullable=False),
        sa.Column("comparison_value", sa.Text(), nullable=True),
        _jsonb("difference_details"),
        _jsonb("evidence"),
        sa.Column(
            "reconciliation_status",
            _enum(
                "reconciliation_results",
                "reconciliation_status",
                "pending",
                "matched",
                "mismatch",
                "under_review",
                "resolved",
                "rejected",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_reason", sa.Text(), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "loan_id IS NOT NULL OR case_id IS NOT NULL",
            name=op.f("ck_reconciliation_results_has_a_subject"),
        ),
        sa.CheckConstraint(
            "evidence IS NULL OR jsonb_typeof(evidence) = 'object'",
            name=op.f("ck_reconciliation_results_evidence_is_object"),
        ),
        sa.CheckConstraint(
            "difference_details IS NULL OR jsonb_typeof(difference_details) = 'object'",
            name=op.f("ck_reconciliation_results_difference_details_is_object"),
        ),
        sa.CheckConstraint(
            "reconciliation_status NOT IN ('resolved', 'rejected') OR "
            "(reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND btrim(review_reason) <> '')",
            name=op.f("ck_reconciliation_results_review_is_recorded"),
        ),
        _fk("reconciliation_results", "loan_id", "loans", "RESTRICT"),
        _fk("reconciliation_results", "case_id", "cases", "CASCADE"),
        _fk("reconciliation_results", "calculation_id", "calculations", "SET NULL"),
        _fk("reconciliation_results", "reviewed_by", "users", None),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_results")),
    )
    op.create_index("ix_reconciliation_results_loan_id", "reconciliation_results", ["loan_id"])
    op.create_index("ix_reconciliation_results_case_id", "reconciliation_results", ["case_id"])
    op.create_index(
        "ix_reconciliation_results_status", "reconciliation_results", ["reconciliation_status"]
    )


def downgrade() -> None:
    op.drop_index("ix_reconciliation_results_status", table_name="reconciliation_results")
    op.drop_index("ix_reconciliation_results_case_id", table_name="reconciliation_results")
    op.drop_index("ix_reconciliation_results_loan_id", table_name="reconciliation_results")
    op.drop_table("reconciliation_results")
    op.drop_index("ix_integration_events_status_created", table_name="integration_events")
    op.drop_table("integration_events")
    op.drop_index("ix_document_source_links_case_id", table_name="document_source_links")
    op.drop_index("ix_document_source_links_loan_id", table_name="document_source_links")
    op.drop_index("ix_document_source_links_document_id", table_name="document_source_links")
    op.drop_table("document_source_links")
