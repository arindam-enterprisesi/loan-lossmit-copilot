"""Builds a loss mitigation case's servicing record (``loan_records``) from the SAP replica (D2).

The record the rules read (balance, payment, next due date, months delinquent, arrears) used to be
simulated. For a case linked to a SAP loan it can now come from the copied SAP tables:

* the balance is what SAP says was disbursed less any principal repaid (or, with no posted
  disbursement, SAP's stored current loan amount);
* the payment is the monthly amount of the loan's newest condition in force;
* arrears and months delinquent come only from planned installments that are past due and not yet
  posted. SAP's own dunning is not used;
* the next due date is the earliest unposted planned installment, or else the condition's first
  installment date rolled forward month by month.

Every figure is worked out in code with ``Decimal`` and its working is stored beside the record
(rules 1 and 2). If SAP holds too little to say (for example an installment is already due by the
condition but the replica has no installment or payment records at all) nothing is built and the
reason is returned: a zero is never invented. A simulated record is never replaced silently, and a
refresh keeps the earlier values in the audit event (rule 6). Only ``sap_sync`` reads schema
``sap``.
"""

from __future__ import annotations

import calendar
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

import sqlalchemy as sa
import yaml
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SapBase
from app.db.enums import CaseLoanRelationship, LoanRecordSource
from app.db.models import Case, CaseLoan, LoanRecord, LoanSourceLink
from app.services import audit
from app.services.analysis_config import CONFIG_DIR, Label, Setting
from app.services.sap_sync.loader import SOURCE_SYSTEM
from app.services.security import CurrentUser

CONFIG_PATH = CONFIG_DIR / "sap_loan_record.yaml"
CENT = Decimal("0.01")
FIGURES = (
    "unpaid_balance",
    "monthly_payment",
    "principal_interest",
    "escrow",
    "next_due_date",
    "months_delinquent",
    "arrears_amount",
)


class SapLoanRecordConfig(BaseModel):
    model_config = {"extra": "forbid"}

    version: str
    label: Label
    source: str
    disbursement_flow_types: Setting[list[str]]
    principal_repayment_flow_types: Setting[list[str]]
    installment_flow_types: Setting[list[str]]
    escrow_amount: Setting[Decimal]
    investor_label: Setting[str]


@lru_cache
def get_config() -> SapLoanRecordConfig:
    return SapLoanRecordConfig.model_validate(yaml.safe_load(CONFIG_PATH.read_text("utf-8")))


class SapDataIncomplete(Exception):
    """SAP holds too little to build the record (and what is missing)."""


class RecordConflict(Exception):
    """A record or link that exists must not be replaced silently."""


@dataclass(frozen=True)
class LoanInputs:
    """What SAP says about one loan, as plain values (nothing here touches the database)."""

    loan_id: uuid.UUID
    contract_number: str
    currency: str
    disbursed: Decimal
    repaid: Decimal
    stored_current_amount: Decimal | None
    monthly_payment: Decimal | None
    first_due: date | None
    pay_day: int | None
    unposted: tuple[tuple[date, Decimal], ...]  # planned installments not yet posted
    has_installment_records: bool
    source_key: dict[str, str]


@dataclass(frozen=True)
class DerivedRecord:
    unpaid_balance: Decimal
    monthly_payment: Decimal
    principal_interest: Decimal
    escrow: Decimal
    next_due_date: date
    months_delinquent: int
    arrears_amount: Decimal
    investor: str
    currency: str
    working: dict[str, str]

    def figures(self) -> dict[str, str]:
        return {name: str(getattr(self, name)) for name in FIGURES}


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _show(value: Decimal) -> str:
    return f"{_cents(value):,.2f}"


def add_months(start: date, months: int, day: int | None = None) -> date:
    index = start.year * 12 + start.month - 1 + months
    year, month = divmod(index, 12)
    wanted = day or start.day
    return date(year, month + 1, min(wanted, calendar.monthrange(year, month + 1)[1]))


def derive(inputs: LoanInputs, reference: date, config: SapLoanRecordConfig) -> DerivedRecord:
    """The record's figures with their working. Pure: raises ``SapDataIncomplete`` instead of
    guessing."""
    working: dict[str, str] = {}
    if inputs.disbursed > 0:
        balance = inputs.disbursed - inputs.repaid
        working["unpaid_balance"] = (
            f"disbursed {_show(inputs.disbursed)} - principal repaid {_show(inputs.repaid)} "
            f"= {_show(balance)}"
        )
    elif inputs.stored_current_amount is not None:
        balance = inputs.stored_current_amount
        working["unpaid_balance"] = (
            f"no posted disbursement in SAP; SAP's stored current loan amount {_show(balance)}"
        )
    else:
        raise SapDataIncomplete("SAP holds no disbursement and no current loan amount")
    if balance < 0:
        raise SapDataIncomplete("the repaid principal is more than was disbursed")
    if inputs.monthly_payment is None:
        raise SapDataIncomplete("the loan's condition has no monthly payment")
    payment = inputs.monthly_payment
    escrow = config.escrow_amount.value
    interest_and_principal = payment - escrow
    if interest_and_principal < 0:
        raise SapDataIncomplete("the escrow amount is more than the monthly payment")
    working["monthly_payment"] = f"the newest condition's payment {_show(payment)}"
    working["escrow"] = f"{_show(escrow)} (the replica holds no escrow figure; set in config)"
    working["principal_interest"] = (
        f"payment {_show(payment)} - escrow {_show(escrow)} = {_show(interest_and_principal)}"
    )

    overdue = [(d, a) for d, a in inputs.unposted if d < reference]
    upcoming = [d for d, _ in inputs.unposted if d >= reference]
    if not inputs.has_installment_records and inputs.first_due and inputs.first_due < reference:
        raise SapDataIncomplete(
            f"the first installment was due {inputs.first_due.isoformat()}, but SAP holds no "
            "installment or payment records for the loan, so arrears cannot be worked out"
        )
    arrears = sum((a for _, a in overdue), Decimal(0))
    months = len({(d.year, d.month) for d, _ in overdue})
    if overdue:
        working["arrears_amount"] = (
            f"{len(overdue)} planned installments past due and not posted as of "
            f"{reference.isoformat()}: {_show(arrears)}"
        )
        working["months_delinquent"] = f"{months} distinct months with an unposted installment"
    else:
        reason = (
            f"no planned installment is past due and unposted as of {reference.isoformat()}"
            if inputs.has_installment_records
            else f"the first installment is not due until {inputs.first_due}"
            if inputs.first_due
            else "no installment is due yet"
        )
        working["arrears_amount"] = f"0.00: {reason}"
        working["months_delinquent"] = f"0: {reason}"

    if upcoming:
        next_due = min(upcoming)
        working["next_due_date"] = "the earliest planned installment not yet posted"
    elif inputs.first_due:
        next_due = inputs.first_due
        while next_due < reference:
            next_due = add_months(next_due, 1, inputs.pay_day)
        working["next_due_date"] = (
            f"the first installment {inputs.first_due.isoformat()}, monthly on day "
            f"{inputs.pay_day or inputs.first_due.day}, next on or after {reference.isoformat()}"
        )
    else:
        raise SapDataIncomplete("SAP gives no installment date to work the next due date from")

    return DerivedRecord(
        unpaid_balance=_cents(balance),
        monthly_payment=_cents(payment),
        principal_interest=_cents(interest_and_principal),
        escrow=_cents(escrow),
        next_due_date=next_due,
        months_delinquent=months,
        arrears_amount=_cents(arrears),
        investor=config.investor_label.value,
        currency=inputs.currency,
        working=working,
    )


# --- reading SAP ------------------------------------------------------------------------------


def _t(name: str) -> sa.Table:
    return SapBase.metadata.tables[f"sap.{name}"]


async def read_inputs(
    session: AsyncSession, loan_id: uuid.UUID, reference: date, config: SapLoanRecordConfig
) -> LoanInputs:
    link = await session.scalar(
        sa.select(LoanSourceLink).where(
            LoanSourceLink.loan_id == loan_id,
            LoanSourceLink.source_system == SOURCE_SYSTEM,
            LoanSourceLink.source_table == "VDARL",
        )
    )
    if link is None:
        raise SapDataIncomplete("this loan has no SAP source link")
    vdarl, vdbepi, vdbeki, vdbepp, vzzkoko = (
        _t(n) for n in ("vdarl", "vdbepi", "vdbeki", "vdbepp", "vzzkoko")
    )
    key = link.source_record_key
    loan = (
        await session.execute(
            sa.select(vdarl).where(
                vdarl.c.mandt == key["mandt"],
                vdarl.c.bukrs == key["bukrs"],
                vdarl.c.sarchiv == key["sarchiv"],
                vdarl.c.ranl == key["ranl"],
            )
        )
    ).one_or_none()
    if loan is None:
        raise SapDataIncomplete("the SAP loan is no longer in the copied tables")

    async def posted(types: list[str]) -> Decimal:
        total = await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(vdbepi.c.bbwhr), 0))
            .select_from(
                vdbepi.join(
                    vdbeki,
                    sa.and_(
                        vdbeki.c.bukrs == vdbepi.c.bukrs, vdbeki.c.rbelkpfd == vdbepi.c.rbelkpfd
                    ),
                )
            )
            .where(
                vdbeki.c.bukrs == loan.bukrs,
                vdbeki.c.ranl == loan.ranl,
                vdbepi.c.sbewart.in_(types),
                sa.func.coalesce(vdbeki.c.sstorno, "") == "",  # not reversed
            )
        )
        return Decimal(total or 0)

    condition = (
        await session.execute(
            sa.select(vzzkoko)
            .where(
                vzzkoko.c.bukrs == loan.bukrs,
                vzzkoko.c.rkey1 == loan.ranl,
                vzzkoko.c.dguel_kk <= reference,
            )
            .order_by(vzzkoko.c.dguel_kk.desc(), vzzkoko.c.nlfd_ang.desc())
            .limit(1)
        )
    ).one_or_none()
    installment_types = config.installment_flow_types.value
    planned = (
        await session.execute(
            sa.select(vdbepp.c.dfaell, vdbepp.c.bbwhr, vdbepp.c.ruzbel, vdbepp.c.sstorno).where(
                vdbepp.c.bukrs == loan.bukrs,
                vdbepp.c.ranl == loan.ranl,
                vdbepp.c.sbewart.in_(installment_types),
            )
        )
    ).all()
    repaid = await posted(config.principal_repayment_flow_types.value)
    unposted = tuple(
        (p.dfaell, Decimal(p.bbwhr or 0))
        for p in planned
        if p.dfaell is not None and not (p.ruzbel or "") and not (p.sstorno or "")
    )
    pay_day = None
    if condition is not None and (condition.day_of_payment or "").isdigit():
        pay_day = int(condition.day_of_payment) or None
    return LoanInputs(
        loan_id=loan_id,
        contract_number=loan.ranl,
        currency=(loan.santwhr or "").strip() or "USD",
        disbursed=await posted(config.disbursement_flow_types.value),
        repaid=repaid,
        stored_current_amount=condition.curr_credit_sum if condition is not None else None,
        monthly_payment=condition.bzahlung if condition is not None else None,
        first_due=(condition.date_first_rate or condition.date_repayment) if condition else None,
        pay_day=pay_day,
        unposted=unposted,
        has_installment_records=bool(planned) or repaid > 0,
        source_key=dict(key),
    )


# --- writing the record -----------------------------------------------------------------------


@dataclass(frozen=True)
class BuildResult:
    status: str  # created | updated | unchanged
    record: LoanRecord


def _snapshot(record: LoanRecord) -> dict[str, str]:
    return {name: str(getattr(record, name)) for name in FIGURES}


async def build_loan_record(
    session: AsyncSession,
    case_id: uuid.UUID,
    loan_id: uuid.UUID,
    *,
    actor: CurrentUser | None = None,
    reference_date: date | None = None,
    config: SapLoanRecordConfig | None = None,
) -> BuildResult:
    """Build or refresh the case's servicing record from SAP. Raises ``SapDataIncomplete`` when SAP
    says too little, and ``RecordConflict`` before replacing a simulated record or another loan."""
    config = config or get_config()
    case = await session.get(Case, case_id)
    if case is None:
        raise RecordConflict("no such case")
    reference = reference_date or case.reference_date or datetime.now(UTC).date()
    derived = derive(await read_inputs(session, loan_id, reference, config), reference, config)

    primary = await session.scalar(
        sa.select(CaseLoan).where(
            CaseLoan.case_id == case_id, CaseLoan.relationship_type == CaseLoanRelationship.PRIMARY
        )
    )
    if primary is not None and primary.loan_id != loan_id:
        raise RecordConflict("the case's primary loan is a different loan")
    existing = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    if existing is not None and existing.source is not LoanRecordSource.SAP_REPLICA:
        raise RecordConflict(
            "the case already has a simulated servicing record; remove it on purpose first"
        )
    if primary is None:
        session.add(CaseLoan(case_id=case_id, loan_id=loan_id))

    key = await _key(session, loan_id)
    provenance: dict[str, Any] = {
        **key,
        "rules": f"sap_loan_record@{config.version}",
        "reference_date": reference.isoformat(),
        "working": derived.working,
    }
    values: dict[str, Any] = {
        "loan_id": key["ranl"],  # the servicer's loan number, as text
        "common_loan_id": loan_id,
        "investor": derived.investor,
        "unpaid_balance": derived.unpaid_balance,
        "monthly_payment": derived.monthly_payment,
        "principal_interest": derived.principal_interest,
        "escrow": derived.escrow,
        "next_due_date": derived.next_due_date,
        "months_delinquent": derived.months_delinquent,
        "arrears_amount": derived.arrears_amount,
        "currency_code": derived.currency,
        "source": LoanRecordSource.SAP_REPLICA,
        "source_system": SOURCE_SYSTEM,
        "source_table": "VDARL",
        "source_record_key": provenance,
    }
    actor_id = uuid.UUID(actor.id) if actor else None
    role = actor.role.value if actor else "system"
    if existing is None:
        record = LoanRecord(case_id=case_id, **values)
        session.add(record)
        await session.flush()
        await audit.record(
            session,
            actor_id=actor_id,
            role=role,
            action="loan_record.built_from_sap",
            entity_type="loan_record",
            entity_id=record.id,
            case_id=case_id,
            after=_snapshot(record),
        )
        return BuildResult("created", record)

    before = _snapshot(existing)
    for name, value in values.items():
        setattr(existing, name, value)
    await session.flush()
    after = _snapshot(existing)
    if after == before:
        return BuildResult("unchanged", existing)
    existing.record_version += 1
    await session.flush()
    await audit.record(
        session,
        actor_id=actor_id,
        role=role,
        action="loan_record.refreshed_from_sap",
        entity_type="loan_record",
        entity_id=existing.id,
        case_id=case_id,
        before=before,
        after=after,
    )
    return BuildResult("updated", existing)


async def _key(session: AsyncSession, loan_id: uuid.UUID) -> dict[str, str]:
    link = await session.scalar(
        sa.select(LoanSourceLink).where(
            LoanSourceLink.loan_id == loan_id, LoanSourceLink.source_table == "VDARL"
        )
    )
    assert link is not None  # read_inputs already required it
    return dict(link.source_record_key)
