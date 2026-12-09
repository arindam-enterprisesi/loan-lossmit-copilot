"""The case communications: draft, read, edit, mark reviewed and record a release (FD 9).

A case the caller cannot see is a 404, so the underwriter never learns that a Pillar 2 case exists.
Acting on a draft is for the loss mitigation specialist; the administrator, who makes no case
decisions, may read and gets 403 on actions. Nothing here sends anything: a release records that a
person released a version and returns its text to copy.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import jobs
from app.api.deps import (
    CaseIdPath,
    case_not_found,
    get_current_user,
    require_may_change,
    require_permission,
)
from app.api.errors import ApiError, forbidden
from app.api.schemas.drafts import (
    DraftAccepted,
    DraftActionOut,
    DraftCheckOut,
    DraftCreateIn,
    DraftFactOut,
    DraftHistoryOut,
    DraftJobAccepted,
    DraftListOut,
    DraftOut,
    DraftReleaseOut,
    DraftSectionEditIn,
    DraftSectionOut,
    DraftState,
    DraftSummaryOut,
    DraftTemplateOut,
    DraftTypeOut,
    DraftVersionIn,
)
from app.api.schemas.jobs import JobOut
from app.db.enums import DraftSectionKind, Permission, Pillar
from app.db.models import Draft
from app.db.session import get_session
from app.services import cases as case_service
from app.services import drafts
from app.services.auth_config import can
from app.services.documents import UploadFailedError
from app.services.draft_templates import get_communications
from app.services.queue import JobQueue, get_queue
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/cases/{case_id}/drafts",
    tags=["drafts"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)

User = Annotated[CurrentUser, Depends(get_current_user)]
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]


def _draft_not_found() -> ApiError:
    return ApiError(404, "not_found", "Draft not found")


async def _visible(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    found = await case_service.get_case(session, user.role, case_id)
    if found is None or found.case.pillar is not Pillar.LOSS_MITIGATION:
        raise case_not_found()


async def _acting(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> None:
    """A case the caller cannot see is a 404 before the role is judged."""
    await _visible(session, user, case_id)
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise forbidden()


async def _draft(
    session: AsyncSession,
    user: CurrentUser,
    case_id: uuid.UUID,
    draft_id: str,
    *,
    acting: bool = False,
) -> Draft:
    await (_acting if acting else _visible)(session, user, case_id)
    try:
        found = await drafts.get_draft(session, case_id, uuid.UUID(draft_id))
    except ValueError:
        raise _draft_not_found() from None
    if found is None:
        raise _draft_not_found()
    return found


def _refused(exc: Exception) -> ApiError:
    """The service's refusals in the contract's shape."""
    if isinstance(exc, drafts.NoSuchSectionError):
        return ApiError(404, "not_found", "The draft has no such section")
    if isinstance(exc, drafts.FixedSectionError):
        return ApiError(422, "fixed_section", "Only the sections written for the draft can change.")
    if isinstance(exc, drafts.ReleaseRefusedError):
        return ApiError(409, exc.code, str(exc), details=exc.details)
    if isinstance(exc, drafts.NotAvailableError):
        return ApiError(409, "not_available_yet", str(exc))
    assert isinstance(exc, drafts.DraftConflictError)
    return ApiError(409, "edit_conflict", str(exc))


REFUSALS = (
    drafts.NoSuchSectionError,
    drafts.FixedSectionError,
    drafts.ReleaseRefusedError,
    drafts.NotAvailableError,
    drafts.DraftConflictError,
)


async def _out(session: AsyncSession, draft: Draft) -> DraftOut:
    view = await drafts.load_view(session, draft)
    job, writing = await jobs.latest_draft_job(session, draft)
    template = get_communications().templates[draft.type].template
    version = view.version
    state: DraftState = view.state
    if version is None:
        state = "writing" if writing else "failed"
    return DraftOut(
        id=draft.id,
        type=draft.type,
        state=state,
        writing=writing,
        out_of_date=view.out_of_date,
        version=version.version if version else None,
        borrower_facing=template.borrower_facing,
        template=DraftTemplateOut(
            id=version.template_id,
            version=version.template_version,
            label=template.label,
            settings_version=version.settings_version,
        )
        if version
        else None,
        sections=[
            DraftSectionOut(
                id=s["id"],
                kind=s["kind"],
                title=s["title"],
                text=s["text"],
                editable=s["kind"] == DraftSectionKind.FREE.value,
                max_chars=s["max_chars"],
            )
            for s in (version.sections if version else [])
        ],
        facts=[DraftFactOut(**f) for f in (version.facts if version else [])],
        check_results=[DraftCheckOut(**c) for c in (version.check_results if version else [])],
        release_blockers=view.blockers,
        actions=[
            DraftActionOut(kind=a.kind, version=a.version, by=a.by, at=a.at, current=a.current)
            for a in view.actions
        ],
        history=[
            DraftHistoryOut(version=v.version, origin=v.origin, by=v.created_by, at=v.created_at)
            for v in view.history
        ],
        job=JobOut.model_validate(job) if job else None,
        notice=drafts.NOT_SENT,
    )


@router.post(
    "",
    status_code=202,
    response_model=DraftAccepted,
    operation_id="createDraft",
)
async def create_draft(
    case_id: CaseIdPath, body: DraftCreateIn, user: User, session: Session, queue: Queue
) -> DraftAccepted:
    """Draft one communication, or draft it again from the case as it is now (a new version; the
    earlier ones stay). The missing-document request needs completeness to list outstanding items;
    the case summary and the status update need a report. A second request while it is being written
    is answered with the same job."""
    await _acting(session, user, case_id)
    await require_may_change(session, case_id, user)
    try:
        job, draft = await jobs.start_draft(session, queue, user, case_id, body.type)
    except REFUSALS as exc:
        raise _refused(exc) from None
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    return DraftAccepted(job=JobOut.model_validate(job), draft_id=draft.id)


@router.get("", response_model=DraftListOut, operation_id="listDrafts")
async def list_drafts(case_id: CaseIdPath, user: User, session: Session) -> DraftListOut:
    """The case's drafts, and which types can be drafted now."""
    await _visible(session, user, case_id)
    unavailable = await drafts.availability(session, case_id)
    held = await drafts.list_drafts(session, case_id)
    by_type = {d.type: d.id for d in held}
    summaries = []
    for draft in held:
        full = await _out(session, draft)
        summaries.append(
            DraftSummaryOut(**full.model_dump(include=set(DraftSummaryOut.model_fields)))
        )
    return DraftListOut(
        types=[
            DraftTypeOut(type=t, available=reason is None, reason=reason, draft_id=by_type.get(t))
            for t, reason in unavailable.items()
        ],
        drafts=summaries,
        notice=drafts.NOT_SENT,
    )


@router.get("/{draft_id}", response_model=DraftOut, operation_id="getDraft")
async def get_draft(case_id: CaseIdPath, draft_id: str, user: User, session: Session) -> DraftOut:
    """The latest version: its sections, the facts it may repeat, what the checks found, and who
    reviewed or recorded the release of which version."""
    return await _out(session, await _draft(session, user, case_id, draft_id))


@router.patch(
    "/{draft_id}/sections/{section_id}",
    response_model=DraftOut,
    operation_id="editDraftSection",
)
async def edit_draft_section(
    case_id: CaseIdPath,
    draft_id: str,
    section_id: str,
    body: DraftSectionEditIn,
    user: User,
    session: Session,
) -> DraftOut:
    """Change one written section. The change is a new version and is checked again."""
    draft = await _draft(session, user, case_id, draft_id, acting=True)
    await require_may_change(session, case_id, user)
    try:
        await jobs.hold_for_person(session, draft)
        await drafts.edit_section(session, user, draft, section_id, body.text, body.version)
    except REFUSALS as exc:
        raise _refused(exc) from None
    return await _out(session, draft)


@router.post(
    "/{draft_id}/sections/{section_id}/regenerate",
    status_code=202,
    response_model=DraftJobAccepted,
    operation_id="regenerateDraftSection",
)
async def regenerate_draft_section(
    case_id: CaseIdPath,
    draft_id: str,
    section_id: str,
    user: User,
    session: Session,
    queue: Queue,
) -> DraftJobAccepted:
    """Have one written section drafted again, as a new version."""
    draft = await _draft(session, user, case_id, draft_id, acting=True)
    await require_may_change(session, case_id, user)
    try:
        job = await jobs.start_regeneration(session, queue, user, draft, section_id)
    except REFUSALS as exc:
        raise _refused(exc) from None
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    return DraftJobAccepted(job=JobOut.model_validate(job))


@router.post(
    "/{draft_id}/review",
    response_model=DraftOut,
    operation_id="reviewDraft",
)
async def review_draft(
    case_id: CaseIdPath, draft_id: str, body: DraftVersionIn, user: User, session: Session
) -> DraftOut:
    """Record that you reviewed this version. It is not a decision."""
    draft = await _draft(session, user, case_id, draft_id, acting=True)
    try:
        await drafts.mark_reviewed(session, user, draft, body.version)
    except REFUSALS as exc:
        raise _refused(exc) from None
    return await _out(session, draft)


@router.post(
    "/{draft_id}/release",
    response_model=DraftReleaseOut,
    operation_id="releaseDraft",
)
async def release_draft(
    case_id: CaseIdPath, draft_id: str, body: DraftVersionIn, user: User, session: Session
) -> DraftReleaseOut:
    """Record the release of a reviewed version and return its text to copy. Refused while it is
    not reviewed, a check is unresolved or it is out of date. The system does not send it."""
    draft = await _draft(session, user, case_id, draft_id, acting=True)
    try:
        text = await drafts.release(session, user, draft, body.version)
    except REFUSALS as exc:
        raise _refused(exc) from None
    return DraftReleaseOut(copy_text=text, notice=drafts.NOT_SENT, draft=await _out(session, draft))
