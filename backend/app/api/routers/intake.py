"""Intake: the investor, loan status and rule set of a case, and the dates a person records.

A case the caller cannot see is a 404, so the underwriter never learns that a Pillar 2 case exists.
Recording a date is for the loss mitigation specialist; the administrator, who makes no case
decisions, may read and gets 403 on recording.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    CaseIdPath,
    case_not_found,
    get_current_user,
    require_may_change,
    require_permission,
)
from app.api.errors import ApiError, forbidden
from app.api.schemas.intake import CaseEventIn, IntakeOut, intake_out
from app.db.enums import Permission, Pillar
from app.db.session import get_session
from app.services import case_events
from app.services import cases as case_service
from app.services.auth_config import can
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/cases/{case_id}",
    tags=["intake"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)

User = Annotated[CurrentUser, Depends(get_current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]
CONFLICTS = ("already_recorded", "already_corrected")  # any other refusal is a 422


async def _visible(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    found = await case_service.get_case(session, user.role, case_id)
    if found is None or found.case.pillar is not Pillar.LOSS_MITIGATION:
        raise case_not_found()


@router.get("/intake", response_model=IntakeOut, operation_id="getIntake")
async def get_intake(case_id: CaseIdPath, user: User, session: Session) -> IntakeOut:
    """The investor and loan status with their source, the rule set and the recorded dates."""
    await _visible(session, user, case_id)
    return intake_out(await case_events.load(session, case_id))


@router.post("/events", status_code=201, response_model=IntakeOut, operation_id="recordCaseEvent")
async def record_case_event(
    case_id: CaseIdPath, body: CaseEventIn, user: User, session: Session
) -> IntakeOut:
    """Record a date, such as the day a request arrived, or correct the current one with a reason.
    The earlier value stays."""
    await _visible(session, user, case_id)
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise forbidden()
    await require_may_change(session, case_id, user)
    try:
        await case_events.record_event(
            session,
            user,
            case_id,
            kind=body.kind,
            event_date=body.event_date,
            corrects=body.corrects,
            reason=body.reason,
        )
    except case_events.CaseEventError as exc:
        status = 409 if exc.code in CONFLICTS else 422
        raise ApiError(status, exc.code, exc.message) from None
    return intake_out(await case_events.load(session, case_id))
