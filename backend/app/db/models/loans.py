"""The common mortgage layer, part 2: one identity per loan and the links to cases and sources.

``loans`` is the canonical loan identity. SAP's loan (``sap.vdarl``) and the copilot's
``loan_records`` both point at it through ``loan_source_links``; neither replaces the other. A loan
can have many cases over time, and a case can reference several loans, so cases connect through
``case_loans`` and ``case_participants`` rather than a one-to-one column.
``loan_financial_snapshots`` holds normalised figures for comparison; the official SAP rows stay
in schema ``sap``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import (
    CaseLoanRelationship,
    FinancialType,
    LoanPartyRelationship,
    ParticipantRole,
    VerificationStatus,
)
from app.db.models._common import (
    created_at_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)

MONEY = sa.Numeric(14, 2)
_KEY_IS_OBJECT = "source_record_key IS NULL OR jsonb_typeof(source_record_key) = 'object'"


class Loan(Base):
    """The canonical loan identity that SAP and the copilot records connect to."""

    __tablename__ = "loans"
    __table_args__ = (sa.Index("ix_loans_tenant_id", "tenant_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=True
    )
    # A readable reference (for example the SAP contract number). Never a key: it is not unique.
    display_ref: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = created_at_column()


class LoanParty(Base):
    __tablename__ = "loan_parties"
    __table_args__ = (
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from",
            name="effective_to_not_before_effective_from",
        ),
        # The same party in the same role from the same date is one relationship, not two.
        sa.UniqueConstraint(
            "loan_id",
            "party_id",
            "relationship_type",
            "effective_from",
            name="uq_loan_parties_relationship",
            postgresql_nulls_not_distinct=True,
        ),
        # At most one current primary party per loan.
        sa.Index(
            "uq_loan_parties_one_current_primary",
            "loan_id",
            unique=True,
            postgresql_where=sa.text("is_primary AND effective_to IS NULL"),
        ),
        sa.Index("ix_loan_parties_party_id", "party_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("loans.id", ondelete="RESTRICT"))
    party_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("parties.id", ondelete="RESTRICT"))
    relationship_type: Mapped[LoanPartyRelationship] = mapped_column(
        enum_type(LoanPartyRelationship, "relationship_type")
    )
    is_primary: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    effective_from: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class LoanSourceLink(Base):
    """Ties a canonical loan to one original record. The SAP key is kept whole.

    An SAP loan is identified by client, company code, archiving indicator and contract number
    together (``vdarl``'s key), never by the contract number alone.
    """

    __tablename__ = "loan_source_links"
    __table_args__ = (
        sa.CheckConstraint(_KEY_IS_OBJECT, name="source_record_key_is_object"),
        sa.CheckConstraint(
            "(sap_client IS NULL AND company_code IS NULL AND sarchiv IS NULL "
            "AND sap_loan_number IS NULL) OR (sap_client IS NOT NULL AND company_code IS NOT NULL "
            "AND sarchiv IS NOT NULL AND sap_loan_number IS NOT NULL)",
            name="sap_key_is_complete_or_absent",
        ),
        # The complete source identity: one link per original record.
        sa.UniqueConstraint(
            "source_system", "source_table", "source_record_key", name="uq_loan_source_links_source"
        ),
        sa.Index("ix_loan_source_links_loan_id", "loan_id"),
        # An SAP loan record (all four key parts) maps to exactly one canonical loan.
        sa.Index(
            "uq_loan_source_links_sap_identity",
            "source_system",
            "source_table",
            "sap_client",
            "company_code",
            "sarchiv",
            "sap_loan_number",
            unique=True,
            postgresql_where=sa.text("sap_loan_number IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("loans.id", ondelete="RESTRICT"))
    source_system: Mapped[str] = mapped_column(sa.String(64))
    source_table: Mapped[str] = mapped_column(sa.String(64))
    source_record_key: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sap_client: Mapped[str | None] = mapped_column(sa.String(3), nullable=True)
    company_code: Mapped[str | None] = mapped_column(sa.String(4), nullable=True)
    sarchiv: Mapped[str | None] = mapped_column(sa.String(1), nullable=True)
    sap_loan_number: Mapped[str | None] = mapped_column(sa.String(13), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class LoanFinancialSnapshot(Base):
    """A normalised figure for comparison and reporting, with its source and date.

    Not a replacement for the SAP records. Each value has one meaning (``financial_type``), a
    currency, a date and a source, so an original loan amount is never mixed with an outstanding
    balance or an AI-extracted figure.
    """

    __tablename__ = "loan_financial_snapshots"
    __table_args__ = (
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_code_format"),
        sa.CheckConstraint(_KEY_IS_OBJECT, name="source_record_key_is_object"),
        sa.UniqueConstraint(
            "loan_id",
            "financial_type",
            "as_of_date",
            "source_system",
            "source_table",
            name="uq_loan_financial_snapshots_figure",
        ),
        sa.Index("ix_loan_financial_snapshots_loan_id_as_of_date", "loan_id", "as_of_date"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("loans.id", ondelete="RESTRICT"))
    financial_type: Mapped[FinancialType] = mapped_column(
        enum_type(FinancialType, "financial_type")
    )
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency_code: Mapped[str] = mapped_column(sa.String(3))
    as_of_date: Mapped[date] = mapped_column(sa.Date)
    source_system: Mapped[str] = mapped_column(sa.String(64))
    source_table: Mapped[str] = mapped_column(sa.String(64))
    source_record_key: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_type(VerificationStatus, "verification_status"),
        default=VerificationStatus.PENDING,
        server_default=VerificationStatus.PENDING.value,
    )
    created_at: Mapped[datetime] = created_at_column()


class CaseLoan(Base):
    """The loans a case is about. One loan can have many cases, and a case several loans."""

    __tablename__ = "case_loans"
    __table_args__ = (
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from",
            name="effective_to_not_before_effective_from",
        ),
        sa.UniqueConstraint(
            "case_id", "loan_id", "relationship_type", name="uq_case_loans_relationship"
        ),
        sa.Index(
            "uq_case_loans_one_primary",
            "case_id",
            unique=True,
            postgresql_where=sa.text("relationship_type = 'primary'"),
        ),
        sa.Index("ix_case_loans_loan_id", "loan_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cases.id", ondelete="CASCADE"))
    loan_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("loans.id", ondelete="RESTRICT"))
    relationship_type: Mapped[CaseLoanRelationship] = mapped_column(
        enum_type(CaseLoanRelationship, "relationship_type"),
        default=CaseLoanRelationship.PRIMARY,
        server_default=CaseLoanRelationship.PRIMARY.value,
    )
    effective_from: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class CaseParticipant(Base):
    """A party in a case. Replaces the free-text ``cases.borrower_names`` list."""

    __tablename__ = "case_participants"
    __table_args__ = (
        sa.CheckConstraint("position >= 0", name="position_non_negative"),
        sa.UniqueConstraint(
            "case_id", "party_id", "participant_role", name="uq_case_participants_role"
        ),
        # The names keep the order the case was entered in.
        sa.UniqueConstraint("case_id", "position", name="uq_case_participants_position"),
        sa.Index(
            "uq_case_participants_one_primary",
            "case_id",
            unique=True,
            postgresql_where=sa.text("is_primary"),
        ),
        sa.Index("ix_case_participants_party_id", "party_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("cases.id", ondelete="CASCADE"))
    party_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("parties.id", ondelete="RESTRICT"))
    participant_role: Mapped[ParticipantRole] = mapped_column(
        enum_type(ParticipantRole, "participant_role"),
        default=ParticipantRole.BORROWER,
        server_default=ParticipantRole.BORROWER.value,
    )
    is_primary: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    position: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()
