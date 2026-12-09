"""The loss mitigation pipeline as the API sends it (``Pipeline`` and ``Event`` in the contract)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.api.schemas.jobs import JobOut
from app.api.schemas.reports import RuleSetOut
from app.db.enums import PipelineStage
from app.services.case_log import LogEvent
from app.services.case_stages import ActionKind, NextAction, StageState, StageStatus


class PipelineAccepted(BaseModel):
    job: JobOut


class NextActionOut(BaseModel):
    kind: ActionKind
    message: str


class StageOutputOut(BaseModel):
    type: Literal["loan_record", "analysis_run", "hardship_profile", "report"]
    id: uuid.UUID


class StageOut(BaseModel):
    stage: PipelineStage
    status: StageStatus
    # Why a stage is blocked, waiting or failed: fixed wording, never document text.
    reason: str | None
    output: StageOutputOut | None
    finished_at: datetime | None


class PipelineOut(BaseModel):
    # The newest pass; null before the first start.
    run_id: uuid.UUID | None
    # The newest pipeline job: poll it while it is queued or running.
    job: JobOut | None
    next_action: NextActionOut
    # The rule set of the investor on the loan record; null without one.
    rule_set: RuleSetOut | None
    stages: list[StageOut]


class EventActorOut(BaseModel):
    id: uuid.UUID | None
    role: str


class EventItemOut(BaseModel):
    type: str
    id: str | None


class PipelineEventOut(BaseModel):
    at: datetime
    actor: EventActorOut
    action: str
    item: EventItemOut
    # IDs, statuses and counts, never document text.
    summary: str


class PipelineEventPage(BaseModel):
    """Newest first. Pass ``next_cursor`` as ``cursor`` for the next page; null at the end."""

    events: list[PipelineEventOut]
    next_cursor: str | None


def stage_out(state: StageState) -> StageOut:
    shown = state.status in ("waiting", "blocked", "failed")
    return StageOut(
        stage=state.stage,
        status=state.status,
        reason=state.reason if shown else None,
        output=StageOutputOut.model_validate(state.output) if state.output else None,
        finished_at=state.finished_at,
    )


def next_action_out(action: NextAction) -> NextActionOut:
    return NextActionOut(kind=action.kind, message=action.message)


def event_out(event: LogEvent) -> PipelineEventOut:
    return PipelineEventOut(
        at=event.at,
        actor=EventActorOut(id=event.actor_id, role=event.role),
        action=event.action,
        item=EventItemOut(type=event.item_type, id=event.item_id),
        summary=event.summary,
    )
