"""Intake (Feature Design 7; research R7, task T076): the dates a person records on a loss
mitigation case, and what the loan record says about its loan.

A kind of date is one chain: a first value, then corrections that each name the one they replace
and say why. Nothing is overwritten (rule 6). A request for assistance is the
``application_received`` event; the pipeline runs without one. The investor and loan status are read
from the loan record, and the rule set is the one the pipeline settings name for that investor: with
no record or no entry, none is assumed. Code works out no date here, and no model is called.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import CaseEventKind, LoanRecordSource
from app.db.models import CaseEvent, LoanRecord, User
from app.services import audit
from app.services.lm_pipeline_config import LoadedPipelineConfig, get_pipeline_config
from app.services.rules_config import LoadedRuleSet
from app.services.security import CurrentUser

SOURCE_LABELS: dict[LoanRecordSource, str] = {
    LoanRecordSource.SYNTHETIC: "Simulated servicing record (demo data)",
    LoanRecordSource.SAP_REPLICA: "Built from the replicated SAP loan tables",
}
NO_RECORD = "This case has no loan record, so no investor or rule set is assumed."
REFUSALS = {
    "already_recorded": "A value of this kind is already recorded. Correct it and give a reason.",
    "already_corrected": "That value has already been corrected. Correct the current one.",
    "unknown_event": "This case has no such value of that kind.",
    "reason_required": "Say why the value is being corrected.",
}


class CaseEventError(Exception):
    """Why a date was not recorded: a fixed code and wording."""

    def __init__(self, code: str) -> None:
        super().__init__(REFUSALS[code])
        self.code = code
        self.message = REFUSALS[code]


@dataclass(frozen=True)
class RecordedEvent:
    event: CaseEvent
    recorded_by_name: str
    current: bool  # nothing corrects it


@dataclass(frozen=True)
class Intake:
    loan_record: LoanRecord | None
    rule_set: LoadedRuleSet | None
    rule_set_source: str | None
    message: str | None  # why there is no rule set
    events: list[RecordedEvent]  # by kind, each kind's chain oldest first


async def history(session: AsyncSession, case_id: uuid.UUID) -> list[RecordedEvent]:
    """Every recorded value of the case, current and earlier."""
    rows = (
        await session.execute(
            sa.select(CaseEvent, User.name)
            .join(User, User.id == CaseEvent.recorded_by)
            .where(CaseEvent.case_id == case_id)
        )
    ).all()
    following = {e.supersedes_id: (e, name) for e, name in rows if e.supersedes_id}
    firsts = {e.kind: (e, name) for e, name in rows if e.supersedes_id is None}
    out: list[RecordedEvent] = []
    for kind in CaseEventKind:
        found = firsts.get(kind)
        while found is not None:
            after = following.get(found[0].id)
            out.append(RecordedEvent(found[0], found[1], current=after is None))
            found = after
    return out


async def current_values(
    session: AsyncSession, case_id: uuid.UUID
) -> dict[CaseEventKind, CaseEvent]:
    """The current value of each recorded kind: the row nothing supersedes."""
    return {r.event.kind: r.event for r in await history(session, case_id) if r.current}


async def load(
    session: AsyncSession, case_id: uuid.UUID, pipeline: LoadedPipelineConfig | None = None
) -> Intake:
    settings = pipeline or get_pipeline_config()
    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    rules = settings.rule_set_for(record.investor) if record else None
    source = message = None
    if record is None:
        message = NO_RECORD
    elif rules is None:
        message = f"No rule set is configured for the investor {record.investor}."
    else:
        source = (
            "Chosen for the investor on the loan record by the pipeline settings, "
            f"version {settings.config.version} ({settings.config.label})."
        )
    return Intake(record, rules, source, message, await history(session, case_id))


async def record_event(
    session: AsyncSession,
    user: CurrentUser,
    case_id: uuid.UUID,
    *,
    kind: CaseEventKind,
    event_date: date,
    corrects: uuid.UUID | None = None,
    reason: str | None = None,
) -> CaseEvent:
    """Record a date, or correct the current one of its kind with a reason. Then bring up to date
    what code alone can."""
    recorded = {r.event.id: r for r in await history(session, case_id)}
    earlier = None
    why = (reason or "").strip() or None
    if corrects is None:
        if any(r.event.kind is kind for r in recorded.values()):
            raise CaseEventError("already_recorded")
        why = None
    else:
        found = recorded.get(corrects)
        if found is None or found.event.kind is not kind:
            raise CaseEventError("unknown_event")
        if not found.current:
            raise CaseEventError("already_corrected")
        if why is None:
            raise CaseEventError("reason_required")
        earlier = found.event
    event = CaseEvent(
        case_id=case_id,
        kind=kind,
        event_date=event_date,
        supersedes_id=corrects,
        reason=why,
        recorded_by=uuid.UUID(user.id),
    )
    try:
        async with session.begin_nested():
            session.add(event)
    except IntegrityError:  # someone else recorded or corrected it just now
        raise CaseEventError("already_corrected" if corrects else "already_recorded") from None
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="lm.event_corrected" if earlier else "lm.event_recorded",
        entity_type="case_event",
        entity_id=event.id,
        case_id=case_id,
        before={"event_date": earlier.event_date.isoformat()} if earlier else None,
        after={"kind": kind.value, "event_date": event_date.isoformat()},
        reason=why,
    )
    from app.services import case_pipeline  # its stages read this module

    await case_pipeline.refresh_code_stages(session, case_id)  # commits the date first
    return event
