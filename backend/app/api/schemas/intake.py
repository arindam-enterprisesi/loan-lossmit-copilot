"""Intake as the API sends it (``IntakeOut`` and ``CaseEventIn`` in the contract)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.api.schemas.reports import RuleSetOut, rule_set_out
from app.db.enums import CaseEventKind, LoanRecordSource
from app.services.case_events import SOURCE_LABELS, Intake, RecordedEvent


class CaseEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: CaseEventKind
    event_date: date
    # The current value of the same kind that this one replaces.
    corrects: uuid.UUID | None = None
    # Required with ``corrects``.
    reason: str | None = Field(default=None, max_length=1000)


class RecordedByOut(BaseModel):
    id: uuid.UUID
    name: str


class CaseEventOut(BaseModel):
    id: uuid.UUID
    kind: CaseEventKind
    event_date: date
    corrects: uuid.UUID | None
    reason: str | None
    recorded_by: RecordedByOut
    recorded_at: datetime
    # False once corrected; the row stays.
    current: bool


class IntakeLoanRecordOut(BaseModel):
    id: uuid.UUID
    loan_number: str
    investor: str
    months_delinquent: int
    arrears_amount: str
    next_due_date: date
    currency_code: str
    source: LoanRecordSource
    source_label: str


class IntakeOut(BaseModel):
    # Null without one: no investor is assumed.
    loan_record: IntakeLoanRecordOut | None
    rule_set: RuleSetOut | None
    rule_set_source: str | None
    # Why there is no rule set.
    message: str | None
    # By kind, each kind's values oldest first.
    events: list[CaseEventOut]


def _event_out(found: RecordedEvent) -> CaseEventOut:
    e = found.event
    return CaseEventOut(
        id=e.id,
        kind=e.kind,
        event_date=e.event_date,
        corrects=e.supersedes_id,
        reason=e.reason,
        recorded_by=RecordedByOut(id=e.recorded_by, name=found.recorded_by_name),
        recorded_at=e.created_at,
        current=found.current,
    )


def intake_out(intake: Intake) -> IntakeOut:
    r = intake.loan_record
    return IntakeOut(
        loan_record=IntakeLoanRecordOut(
            id=r.id,
            loan_number=r.loan_id,
            investor=r.investor,
            months_delinquent=r.months_delinquent,
            arrears_amount=str(r.arrears_amount),
            next_due_date=r.next_due_date,
            currency_code=r.currency_code,
            source=r.source,
            source_label=SOURCE_LABELS[r.source],
        )
        if r
        else None,
        rule_set=rule_set_out(intake.rule_set.snapshot()["rule_set"]) if intake.rule_set else None,
        rule_set_source=intake.rule_set_source,
        message=intake.message,
        events=[_event_out(e) for e in intake.events],
    )
