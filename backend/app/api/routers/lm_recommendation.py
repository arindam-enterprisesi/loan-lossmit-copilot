"""The loss mitigation recommendation: read the waterfall, override a condition, sign off (FD 8.7).

Reading needs a logged-in user and a case that user may see (otherwise 404). Starting the rules,
overriding a condition and signing off are for the loss mitigation specialist only: the underwriter
cannot see a Pillar 2 case (404) and the administrator, who maintains the rule set and makes no case
decisions, gets 403. ``POST`` applies the rule set in code, then the agents
(``app.agents.loss_mitigation.run``) write the report on the same run; re-running one agent writes
its next version.

A person may leave notes on parts of the report; a note never changes the report's text.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.jobs import NothingToRerunError, start_agents
from app.api.deps import (
    CaseIdPath,
    case_not_found,
    get_current_user,
    require_may_change,
    require_permission,
)
from app.api.errors import ApiError, forbidden
from app.api.schemas.jobs import JobOut
from app.api.schemas.reports import (
    AnnotationIn,
    LmRecommendationOut,
    OverrideIn,
    RecommendationRunAccepted,
    ReturnIn,
    SignOffIn,
    SignOffResult,
    recommendation_from_view,
    sign_off_from_row,
)
from app.db.enums import AgentName, Permission, ReportKind, WaterfallStatus
from app.db.session import get_session
from app.services import cases as case_service
from app.services import recommendation_runs, reports, review_conditions
from app.services.auth_config import can
from app.services.documents import UploadFailedError
from app.services.queue import JobQueue, get_queue
from app.services.security import CurrentUser

router = APIRouter(prefix="/cases/{case_id}/lm-recommendation", tags=["lm-recommendation"])

User = Annotated[CurrentUser, Depends(get_current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]
Reader = Depends(require_permission(Permission.STAFF))
Reviewer = Depends(require_permission(Permission.LOSS_MITIGATION_ACT))
Queue = Annotated[JobQueue, Depends(get_queue)]


async def _visible(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    if await case_service.get_case(session, user.role, case_id) is None:
        raise case_not_found()


@router.post(
    "",
    status_code=202,
    response_model=RecommendationRunAccepted,
    operation_id="runLmRecommendation",
    dependencies=[Reviewer],
)
async def run_lm_recommendation(
    case_id: CaseIdPath,
    user: User,
    session: Session,
    queue: Queue,
    use_model_routing: bool | None = None,
) -> RecommendationRunAccepted:
    """Apply the investor's rule set to the case, in code: each option's conditions, the waterfall
    and the lender view. Poll the job, then read ``/latest``. A judgement nobody has confirmed
    (hardship duration, intent) is reported as needing confirmation, never assumed. Earlier
    overrides carry to the new result with the system's own status beside them."""
    await _visible(session, user, case_id)
    await require_may_change(session, case_id, user)
    try:
        await recommendation_runs.rule_set_for_case(session, case_id)  # before anything is queued
        job = await recommendation_runs.start_recommendation(
            session, queue, user, case_id, use_model_routing=use_model_routing
        )
    except recommendation_runs.RuleSetError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    return RecommendationRunAccepted(job=JobOut.model_validate(job))


@router.post(
    "/latest/agents/{agent}/rerun",
    status_code=202,
    response_model=RecommendationRunAccepted,
    operation_id="rerunLmAgent",
    dependencies=[Reviewer],
)
async def rerun_lm_agent(
    case_id: CaseIdPath,
    agent: AgentName,
    user: User,
    session: Session,
    queue: Queue,
    use_model_routing: bool | None = None,
) -> RecommendationRunAccepted:
    """Run one agent again on the newest waterfall, from the others' stored outputs."""
    await _visible(session, user, case_id)
    await require_may_change(session, case_id, user)
    try:
        job = await start_agents(
            session, queue, user, case_id, "lm", agent, use_model_routing=use_model_routing
        )
    except NothingToRerunError:
        raise ApiError(404, "not_found", "No recommendation has been made for this case") from None
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    return RecommendationRunAccepted(job=JobOut.model_validate(job))


@router.get(
    "/latest",
    response_model=LmRecommendationOut,
    operation_id="getLatestLmRecommendation",
    dependencies=[Reader],
)
async def get_latest_lm_recommendation(
    case_id: CaseIdPath, user: User, session: Session
) -> LmRecommendationOut:
    """The waterfall (each option with its status and conditions), the lender view with its
    working, the rule set with its banner, any overrides, and the report once there is one."""
    await _visible(session, user, case_id)
    run = await reports.latest_waterfall_run(session, case_id)
    if run is None:
        raise ApiError(404, "not_found", "No recommendation has been made for this case")
    return recommendation_from_view(await reports.load_waterfall_view(session, run))


@router.put(
    "/latest/conditions/{condition_id}/override",
    response_model=LmRecommendationOut,
    operation_id="overrideLmCondition",
    dependencies=[Reviewer],
)
async def override_condition(
    case_id: CaseIdPath, condition_id: str, body: OverrideIn, user: User, session: Session
) -> LmRecommendationOut:
    """Override a condition, with a reason. The statuses recompute at once; the rules' own status
    stays beside the override. Choosing the status the rules found removes it."""
    await _visible(session, user, case_id)
    await require_may_change(session, case_id, user)
    try:
        view = await review_conditions.override_condition(
            session,
            user,
            case_id,
            condition_id,
            status=WaterfallStatus(body.status),
            reason=body.reason,
        )
    except review_conditions.ReviewError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    return recommendation_from_view(view)


@router.post(
    "/latest/annotations",
    status_code=201,
    response_model=LmRecommendationOut,
    operation_id="addLmAnnotation",
    dependencies=[Reader],
)
async def add_annotation(
    case_id: CaseIdPath, body: AnnotationIn, user: User, session: Session
) -> LmRecommendationOut:
    """Leave a note on one part of the newest report. Notes are only added; the report's text is
    never changed."""
    await _visible(
        session, user, case_id
    )  # a case the caller cannot see is a 404, whatever the role
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise forbidden()
    await require_may_change(session, case_id, user)
    try:
        view = await review_conditions.add_annotation(
            session, user, case_id, section=body.section, text=body.text
        )
    except review_conditions.ReviewError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    return recommendation_from_view(view)


@router.post(
    "/latest/sign-off",
    status_code=201,
    response_model=SignOffResult,
    operation_id="signOffLmRecommendation",
    dependencies=[Reviewer],
)
async def sign_off(
    case_id: CaseIdPath, body: SignOffIn, user: User, session: Session
) -> SignOffResult:
    """Records a review. Not a decision."""
    await _visible(session, user, case_id)
    try:
        record, extra = await review_conditions.sign_off(
            session, user, case_id, ReportKind.LM_RECOMMENDATION, note=body.note
        )
    except review_conditions.ReviewError as exc:
        raise ApiError(exc.status, exc.code, exc.message, details=exc.details) from None
    report = await reports.latest_report(session, case_id, ReportKind.LM_RECOMMENDATION)
    assert report is not None
    return SignOffResult(
        sign_off=sign_off_from_row(record),
        report_status=report.status,
        pending_conditions=extra["pending_conditions"],
    )


@router.post(
    "/latest/return",
    response_model=LmRecommendationOut,
    operation_id="returnLmRecommendation",
    dependencies=[Reviewer],
)
async def return_recommendation(
    case_id: CaseIdPath, body: ReturnIn, user: User, session: Session
) -> LmRecommendationOut:
    """The second reviewer returns the report to the first, with a reason. Not a decision."""
    await _visible(session, user, case_id)
    try:
        view = await review_conditions.return_review(session, user, case_id, reason=body.reason)
    except review_conditions.ReviewError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    return recommendation_from_view(view)
