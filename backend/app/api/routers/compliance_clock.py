"""The compliance clock: what is due on a loss mitigation case and what is on hold.

A case the caller cannot see is a 404, so the underwriter never learns that a Pillar 2 case exists.
Acting on an item is for the loss mitigation specialist; the administrator, who makes no case
decisions, may read and gets 403 on actions. Not legal advice, and nothing here says whether anyone
complied.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CaseIdPath, case_not_found, get_current_user, require_permission
from app.api.errors import ApiError, forbidden
from app.api.schemas.compliance_clock import (
    ComplianceClockOut,
    TimingDealtWithIn,
    TimingHoldOverrideIn,
    clock_out,
)
from app.db.enums import Permission, Pillar
from app.db.session import get_session
from app.services import cases as case_service
from app.services import timing_runs
from app.services.auth_config import can
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/cases/{case_id}/compliance-clock",
    tags=["compliance-clock"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)

User = Annotated[CurrentUser, Depends(get_current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]


async def _visible(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    found = await case_service.get_case(session, user.role, case_id)
    if found is None or found.case.pillar is not Pillar.LOSS_MITIGATION:
        raise case_not_found()


def _refused(exc: timing_runs.TimingError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


async def _item_id(
    session: AsyncSession, user: CurrentUser, case_id: uuid.UUID, item_id: str
) -> uuid.UUID:
    """A case the caller cannot see is a 404 before the role is judged."""
    await _visible(session, user, case_id)
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise forbidden()
    try:
        return uuid.UUID(item_id)
    except ValueError:
        raise _refused(timing_runs.TimingError("not_found")) from None


async def _clock(session: AsyncSession, case_id: uuid.UUID) -> ComplianceClockOut:
    found = clock_out(await timing_runs.load(session, case_id))
    await session.commit()  # items worked out for this reading are kept
    return found


@router.get("", response_model=ComplianceClockOut, operation_id="getComplianceClock")
async def get_compliance_clock(
    case_id: CaseIdPath, user: User, session: Session
) -> ComplianceClockOut:
    """The case's timing items, each with the paragraph it comes from, its date with the working and
    its status against the date in use. Not legal advice."""
    await _visible(session, user, case_id)
    return await _clock(session, case_id)


@router.post(
    "/items/{item_id}/dealt-with",
    status_code=201,
    response_model=ComplianceClockOut,
    operation_id="markTimingItemDealtWith",
)
async def mark_timing_item_dealt_with(
    case_id: CaseIdPath, item_id: str, body: TimingDealtWithIn, user: User, session: Session
) -> ComplianceClockOut:
    """Record, with a reason, that a person dealt with this item. It then holds nothing."""
    found = await _item_id(session, user, case_id, item_id)
    try:
        await timing_runs.mark_dealt_with(session, user, case_id, found, body.reason)
    except timing_runs.TimingError as exc:
        raise _refused(exc) from None
    return await _clock(session, case_id)


@router.post(
    "/items/{item_id}/hold-override",
    status_code=201,
    response_model=ComplianceClockOut,
    operation_id="overrideTimingHold",
)
async def override_timing_hold(
    case_id: CaseIdPath, item_id: str, body: TimingHoldOverrideIn, user: User, session: Session
) -> ComplianceClockOut:
    """Let one held step proceed, with a reason. The override stays visible and belongs to this
    item only."""
    found = await _item_id(session, user, case_id, item_id)
    try:
        await timing_runs.override_hold(
            session,
            user,
            case_id,
            found,
            step=body.step,
            draft_type=body.draft_type,
            reason=body.reason,
        )
    except timing_runs.TimingError as exc:
        raise _refused(exc) from None
    return await _clock(session, case_id)
