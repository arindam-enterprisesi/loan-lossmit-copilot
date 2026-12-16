"""The compliance clock as the API sends it (``ComplianceClockOut`` in the contract)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import DraftType, TimingActionKind, TimingStep
from app.services import timing, timing_runs


class TimingDealtWithIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(max_length=1000)


class TimingHoldOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: TimingStep
    # Required for a release, and only for a release.
    draft_type: DraftType | None = None
    reason: str = Field(max_length=1000)


class TimingHold(BaseModel):
    step: TimingStep
    draft_type: DraftType | None
    overridden: bool


class TimingPersonOut(BaseModel):
    id: uuid.UUID
    name: str


class TimingActionOut(BaseModel):
    kind: TimingActionKind
    step: TimingStep | None
    draft_type: DraftType | None
    reason: str
    by: TimingPersonOut
    at: datetime


class TimingItemOut(BaseModel):
    id: uuid.UUID
    rule_id: str
    title: str
    passage_id: str
    label: Literal["illustrative", "authoritative"]
    due_date: date | None
    # How code reached the date, or why there is none.
    working: str
    status: timing.Status
    holds: list[TimingHold]
    actions: list[TimingActionOut]
    facts_to_check: list[str]


class ComplianceClockOut(BaseModel):
    date_in_use: date
    date_source: Literal["reference_date", "today"]
    notice: str
    # Set when no timing rules are configured.
    message: str | None
    items: list[TimingItemOut]


def _item(found: timing_runs.ClockItem) -> TimingItemOut:
    return TimingItemOut(
        id=found.item.id,
        rule_id=found.rule.id,
        title=found.rule.title,
        passage_id=found.item.passage_id,
        label=found.label,
        due_date=found.item.due_date,
        working=found.item.working,
        status=found.status,
        holds=[
            TimingHold(step=h.step, draft_type=h.draft_type, overridden=h.overridden)
            for h in found.holds
        ],
        actions=[
            TimingActionOut(
                kind=a.action.kind,
                step=a.action.step,
                draft_type=a.action.draft_type,
                reason=a.action.reason,
                by=TimingPersonOut(id=a.action.by, name=a.by_name),
                at=a.action.at,
            )
            for a in found.actions
        ],
        facts_to_check=found.facts_to_check,
    )


def clock_out(clock: timing_runs.Clock) -> ComplianceClockOut:
    return ComplianceClockOut(
        date_in_use=clock.date_in_use,
        date_source=clock.date_source,
        notice=timing_runs.NOTICE,
        message=clock.message,
        items=[_item(i) for i in clock.items],
    )
