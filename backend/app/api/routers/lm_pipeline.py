"""The loss mitigation pipeline: start it, see where the case stands, read its event log.

A case the caller cannot see is a 404, so the underwriter never learns that a Pillar 2 case exists,
on any of these. Starting is for the loss mitigation specialist; the administrator, who makes no
case decisions, gets 403.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.jobs import latest_pipeline_job, start_pipeline
from app.api.deps import (
    CaseIdPath,
    case_not_found,
    get_current_user,
    require_may_change,
    require_permission,
)
from app.api.errors import ApiError, forbidden
from app.api.schemas.jobs import JobOut
from app.api.schemas.lm_pipeline import (
    PipelineAccepted,
    PipelineEventPage,
    PipelineOut,
    event_out,
    next_action_out,
    stage_out,
)
from app.api.schemas.reports import rule_set_out
from app.db.enums import Permission, Pillar
from app.db.session import get_session
from app.services import case_log, pipeline_view
from app.services import cases as case_service
from app.services.auth_config import can
from app.services.documents import UploadFailedError
from app.services.queue import JobQueue, get_queue
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/cases/{case_id}/lm-pipeline",
    tags=["lm-pipeline"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)

User = Annotated[CurrentUser, Depends(get_current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]


async def _visible(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    found = await case_service.get_case(session, user.role, case_id)
    if found is None or found.case.pillar is not Pillar.LOSS_MITIGATION:
        raise case_not_found()


@router.post("", status_code=202, response_model=PipelineAccepted, operation_id="startLmPipeline")
async def start_lm_pipeline(
    case_id: CaseIdPath,
    user: User,
    session: Session,
    queue: Queue,
    use_model_routing: bool | None = None,
) -> PipelineAccepted:
    """Start the case's pipeline, or continue it. It runs what code can, stops where a person must
    act and never confirms a judgement. A second start while one is queued or running is answered
    with that job."""
    await _visible(session, user, case_id)
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise forbidden()
    await require_may_change(session, case_id, user)
    try:
        job = await start_pipeline(
            session, queue, user, case_id, use_model_routing=use_model_routing
        )
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    return PipelineAccepted(job=JobOut.model_validate(job))


@router.get("", response_model=PipelineOut, operation_id="getLmPipeline")
async def get_lm_pipeline(case_id: CaseIdPath, user: User, session: Session) -> PipelineOut:
    """Each stage's status, what is waiting on a person and what is out of date."""
    await _visible(session, user, case_id)
    job, active = await latest_pipeline_job(session, case_id)
    view = await pipeline_view.load(session, case_id, job=job, active=active)
    return PipelineOut(
        run_id=view.run_id,
        job=JobOut.model_validate(view.job) if view.job else None,
        next_action=next_action_out(view.next_action),
        rule_set=rule_set_out(view.rule_set.snapshot()["rule_set"]) if view.rule_set else None,
        stages=[stage_out(s) for s in view.stages],
    )


@router.get("/events", response_model=PipelineEventPage, operation_id="listLmPipelineEvents")
async def list_lm_pipeline_events(
    case_id: CaseIdPath,
    user: User,
    session: Session,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> PipelineEventPage:
    """What people, stages and agents did on the case, newest first."""
    await _visible(session, user, case_id)
    try:
        events, following = await case_log.page(session, case_id, cursor=cursor, limit=limit)
    except case_log.CursorError:
        raise ApiError(422, "validation_failed", "That cursor is not one this log gave.") from None
    return PipelineEventPage(events=[event_out(e) for e in events], next_cursor=following)
