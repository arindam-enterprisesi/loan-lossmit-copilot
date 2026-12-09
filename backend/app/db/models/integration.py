"""The common mortgage layer, part 3: document links, sync events and reconciliation.

``document_source_links`` ties an uploaded document to the SAP record it concerns.
``integration_events`` records every copy between SAP and the copilot, with an idempotency id so a
delivery that arrives twice is processed once. ``reconciliation_results`` makes a difference
between an SAP value and a value the copilot read or calculated visible instead of overwriting
either: both values stay, the difference is stored with its working, and a person's resolution
records who, when and why. Nothing here holds document text.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import IntegrationEventType, ProcessingStatus, ReconciliationStatus
from app.db.models._common import (
    TIMESTAMPTZ,
    created_at_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)


class DocumentSourceLink(Base):
    __tablename__ = "document_source_links"
    __table_args__ = (
        sa.CheckConstraint(
            "jsonb_typeof(source_record_key) = 'object'", name="source_record_key_is_object"
        ),
        sa.UniqueConstraint(
            "document_id",
            "source_system",
            "source_table",
            "source_record_key",
            name="uq_document_source_links_source",
        ),
        sa.Index("ix_document_source_links_document_id", "document_id"),
        sa.Index("ix_document_source_links_loan_id", "loan_id"),
        sa.Index("ix_document_source_links_case_id", "case_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("documents.id", ondelete="CASCADE")
    )
    source_system: Mapped[str] = mapped_column(sa.String(64))
    source_table: Mapped[str] = mapped_column(sa.String(64))
    source_record_key: Mapped[dict[str, Any]] = mapped_column(JSONB)
    loan_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("loans.id", ondelete="RESTRICT"), nullable=True
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=True
    )
    document_type: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class IntegrationEvent(Base):
    """One copy of a record between systems. ``event_id`` makes redelivery harmless."""

    __tablename__ = "integration_events"
    __table_args__ = (
        sa.CheckConstraint("retry_count >= 0", name="retry_count_non_negative"),
        sa.CheckConstraint(
            "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'",
            name="source_record_key_is_object",
        ),
        sa.UniqueConstraint("event_id", name="uq_integration_events_event_id"),
        sa.Index("ix_integration_events_status_created", "processing_status", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    source_system: Mapped[str] = mapped_column(sa.String(64))
    target_system: Mapped[str] = mapped_column(sa.String(64))
    entity_type: Mapped[str] = mapped_column(sa.String(64))
    source_record_key: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    event_type: Mapped[IntegrationEventType] = mapped_column(
        enum_type(IntegrationEventType, "event_type")
    )
    event_id: Mapped[str] = mapped_column(sa.String(128))
    # A reference to the change (keys and counts), never document or borrower text.
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    processing_status: Mapped[ProcessingStatus] = mapped_column(
        enum_type(ProcessingStatus, "processing_status"),
        default=ProcessingStatus.PENDING,
        server_default=ProcessingStatus.PENDING.value,
    )
    retry_count: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    processed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)


class ReconciliationResult(Base):
    """An SAP value against a value the copilot read or calculated. Neither is overwritten."""

    __tablename__ = "reconciliation_results"
    __table_args__ = (
        sa.CheckConstraint("loan_id IS NOT NULL OR case_id IS NOT NULL", name="has_a_subject"),
        sa.CheckConstraint(
            "evidence IS NULL OR jsonb_typeof(evidence) = 'object'", name="evidence_is_object"
        ),
        sa.CheckConstraint(
            "difference_details IS NULL OR jsonb_typeof(difference_details) = 'object'",
            name="difference_details_is_object",
        ),
        # A resolved or rejected difference says who reviewed it, when and why.
        sa.CheckConstraint(
            "reconciliation_status NOT IN ('resolved', 'rejected') OR "
            "(reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND btrim(review_reason) <> '')",
            name="review_is_recorded",
        ),
        sa.Index("ix_reconciliation_results_loan_id", "loan_id"),
        sa.Index("ix_reconciliation_results_case_id", "case_id"),
        sa.Index("ix_reconciliation_results_status", "reconciliation_status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("loans.id", ondelete="RESTRICT"), nullable=True
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=True
    )
    # The calculation that produced the difference (so its working can be shown, rule 1).
    calculation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("calculations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    entity_type: Mapped[str] = mapped_column(sa.String(64))
    field_name: Mapped[str] = mapped_column(sa.String(64))
    source_system: Mapped[str] = mapped_column(sa.String(64))
    source_value: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    comparison_system: Mapped[str] = mapped_column(sa.String(64))
    comparison_value: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    # {value, working} for the difference, plus the as-of dates and currency compared.
    difference_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Document line ids, SAP record keys and rule ids behind the comparison (rule 2).
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    reconciliation_status: Mapped[ReconciliationStatus] = mapped_column(
        enum_type(ReconciliationStatus, "reconciliation_status"),
        default=ReconciliationStatus.PENDING,
        server_default=ReconciliationStatus.PENDING.value,
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    review_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
