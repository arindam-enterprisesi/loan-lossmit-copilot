"""Applications from the borrower portal, and what happens to them (docs/product-plan.md).

Declared answers, checks, evaluations, outcomes and proposals are added, never overwritten.
The application's status lives on ``cases.status`` only.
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
    CheckKind,
    CheckResult,
    EvaluationMode,
    ExceptionStatus,
    FileNoteKind,
    Lane,
    MatchStatus,
    Outcome,
    Product,
    ProposalStatus,
    RequestStatus,
)
from app.db.models._common import (
    TIMESTAMPTZ,
    created_at_column,
    currency_check,
    currency_code_column,
    enum_type,
    tenant_id_column,
    uuid_pk,
)

MONEY = sa.Numeric(14, 2)
RATE = sa.Numeric(7, 4)


def _case_fk(**kwargs: Any) -> Mapped[uuid.UUID]:
    return mapped_column(
        sa.ForeignKey("cases.id", ondelete="CASCADE"), index=True, nullable=False, **kwargs
    )


def _user_fk(nullable: bool = False) -> Mapped[Any]:
    return mapped_column(sa.ForeignKey("users.id"), nullable=nullable)


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        sa.UniqueConstraint("case_id", name="uq_applications_case_id"),
        sa.CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
        sa.CheckConstraint("term_months IS NULL OR term_months > 0", name="term_positive"),
        currency_check(),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    borrower_user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    product: Mapped[Product] = mapped_column(enum_type(Product, "product"))
    # What was asked for. Revised terms are separate records and never change these.
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    term_months: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    purpose: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    currency_code: Mapped[str] = currency_code_column()
    submitted_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class ApplicationVersion(Base):
    """One saved set of the borrower's declared answers. Citable as evidence."""

    __tablename__ = "application_versions"
    __table_args__ = (
        sa.UniqueConstraint("case_id", "version", name="uq_application_versions_case_id_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    version: Mapped[int] = mapped_column(sa.Integer)
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Why staff corrected the answers. Empty for the borrower's own saves.
    reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class ApplicationConsent(Base):
    __tablename__ = "application_consents"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    consent_key: Mapped[str] = mapped_column(sa.String(64))
    wording: Mapped[str] = mapped_column(sa.Text)
    wording_version: Mapped[str] = mapped_column(sa.String(32))
    accepted_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class InformationRequest(Base):
    __tablename__ = "information_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    message: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[RequestStatus] = mapped_column(
        enum_type(RequestStatus, "status"), default=RequestStatus.OPEN
    )
    created_by: Mapped[uuid.UUID] = _user_fk()
    closed_by: Mapped[uuid.UUID | None] = _user_fk(nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class BorrowerMessage(Base):
    """A message a person wrote and released. The portal shows nothing else from staff."""

    __tablename__ = "borrower_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    body: Mapped[str] = mapped_column(sa.Text)
    released_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class CaseStatusChange(Base):
    __tablename__ = "case_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    from_status: Mapped[str] = mapped_column(sa.String(32))
    to_status: Mapped[str] = mapped_column(sa.String(32))
    reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    actor_id: Mapped[uuid.UUID | None] = _user_fk(nullable=True)  # None: the system
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class VerificationCheck(Base):
    """Newest row of a kind is the current one."""

    __tablename__ = "verification_checks"
    __table_args__ = (currency_check(),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    kind: Mapped[CheckKind] = mapped_column(enum_type(CheckKind, "kind"))
    result: Mapped[CheckResult] = mapped_column(enum_type(CheckResult, "result"))
    note: Mapped[str] = mapped_column(sa.Text)  # the evidence the person relied on
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)  # existing exposure
    currency_code: Mapped[str] = currency_code_column()
    recorded_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class PolicyEvaluation(Base):
    """One run of a policy pack over one set of inputs, with the inputs, so it can be replayed."""

    __tablename__ = "policy_evaluations"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    mode: Mapped[EvaluationMode] = mapped_column(enum_type(EvaluationMode, "mode"))
    pack_version: Mapped[str] = mapped_column(sa.String(64))
    pack_hash: Mapped[str] = mapped_column(sa.String(64))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    figures: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    lane: Mapped[Lane] = mapped_column(enum_type(Lane, "lane"))
    created_by: Mapped[uuid.UUID | None] = _user_fk(nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPTZ, server_default=sa.func.clock_timestamp(), nullable=False
    )


class PolicyException(Base):
    __tablename__ = "policy_exceptions"

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    rule_id: Mapped[str] = mapped_column(sa.String(64))
    reason: Mapped[str] = mapped_column(sa.Text)
    compensating_factors: Mapped[str] = mapped_column(sa.Text)
    expires_on: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    status: Mapped[ExceptionStatus] = mapped_column(
        enum_type(ExceptionStatus, "status"), default=ExceptionStatus.RAISED
    )
    raised_by: Mapped[uuid.UUID] = _user_fk()
    reviewed_by: Mapped[uuid.UUID | None] = _user_fk(nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    return_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class LoanTermProposal(Base):
    """Revised terms sent to a borrower. Their response is not an outcome."""

    __tablename__ = "loan_term_proposals"
    __table_args__ = (currency_check(),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    amount: Mapped[Decimal] = mapped_column(MONEY)
    term_months: Mapped[int] = mapped_column(sa.Integer)
    annual_rate: Mapped[Decimal] = mapped_column(RATE)
    instalment: Mapped[Decimal] = mapped_column(MONEY)
    total_repayable: Mapped[Decimal] = mapped_column(MONEY)
    currency_code: Mapped[str] = currency_code_column()
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("policy_evaluations.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[ProposalStatus] = mapped_column(
        enum_type(ProposalStatus, "status"), default=ProposalStatus.SENT
    )
    inputs_changed: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    sent_by: Mapped[uuid.UUID] = _user_fk()
    responded_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class ApplicationOutcome(Base):
    """What a person recorded. Rows are only added; reopening keeps the old one."""

    __tablename__ = "application_outcomes"
    __table_args__ = (currency_check(),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    outcome: Mapped[Outcome] = mapped_column(enum_type(Outcome, "outcome"))
    reasons: Mapped[str] = mapped_column(sa.Text)
    report_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    evaluation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("policy_evaluations.id", ondelete="CASCADE"), index=True, nullable=True
    )
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("loan_term_proposals.id", ondelete="CASCADE"), index=True, nullable=True
    )
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    term_months: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    annual_rate: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    currency_code: Mapped[str] = currency_code_column()
    recorded_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPTZ, server_default=sa.func.clock_timestamp(), nullable=False
    )


class ServicingAccount(Base):
    """A synthetic servicer register: the loans a hardship request can be matched to."""

    __tablename__ = "servicing_accounts"
    __table_args__ = (
        sa.UniqueConstraint("loan_number", name="uq_servicing_accounts_loan_number"),
        currency_check(),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    loan_number: Mapped[str] = mapped_column(sa.String(32))
    borrower_name: Mapped[str] = mapped_column(sa.String(200))
    date_of_birth: Mapped[date] = mapped_column(sa.Date)
    postal_code: Mapped[str] = mapped_column(sa.String(16))
    record: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the loan record figures, as strings
    currency_code: Mapped[str] = currency_code_column()
    created_at: Mapped[datetime] = created_at_column()


class LoanMatchRequest(Base):
    __tablename__ = "loan_match_requests"
    __table_args__ = (sa.UniqueConstraint("case_id", name="uq_loan_match_requests_case_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    loan_number: Mapped[str] = mapped_column(sa.String(32))
    date_of_birth: Mapped[date] = mapped_column(sa.Date)
    postal_code: Mapped[str] = mapped_column(sa.String(16))
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("servicing_accounts.id"), index=True, nullable=True
    )
    status: Mapped[MatchStatus] = mapped_column(
        enum_type(MatchStatus, "status"), default=MatchStatus.PENDING
    )
    confirmed_by: Mapped[uuid.UUID | None] = _user_fk(nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = created_at_column()


class FileNote(Base):
    """Something a person noted on a file: that they looked at a point, that a condition is met,
    or that a debt is paid off by the loan. Only added; the newest about a thing counts."""

    __tablename__ = "file_notes"
    __table_args__ = (currency_check(),)

    id: Mapped[uuid.UUID] = uuid_pk()
    case_id: Mapped[uuid.UUID] = _case_fk()
    kind: Mapped[FileNoteKind] = mapped_column(enum_type(FileNoteKind, "kind"))
    item_key: Mapped[str] = mapped_column(sa.String(120))
    subject: Mapped[str] = mapped_column(sa.Text)  # what was looked at, as it was then
    note: Mapped[str] = mapped_column(sa.Text)
    applies: Mapped[bool] = mapped_column(default=True, server_default=sa.true())
    monthly_payment: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency_code: Mapped[str] = currency_code_column()
    recorded_by: Mapped[uuid.UUID] = _user_fk()
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPTZ, server_default=sa.func.clock_timestamp(), nullable=False
    )
