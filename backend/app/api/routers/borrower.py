"""The borrower portal. A borrower reaches only their own application, and only here."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    CaseIdPath,
    get_current_user,
    get_storage,
    require_permission,
)
from app.api.errors import ApiError
from app.db.enums import DocumentType, Permission, SuppliedBy
from app.db.session import get_session
from app.services import documents as document_service
from app.services import lending_views, portal
from app.services import review as review_service
from app.services.auth_config import get_auth_config
from app.services.ingestion_config import IngestionConfig, get_ingestion_config
from app.services.portal_config import get_portal_config
from app.services.queue import JobQueue, get_queue
from app.services.security import CurrentUser, create_access_token
from app.storage import Storage

Session = Annotated[AsyncSession, Depends(get_session)]
User = Annotated[CurrentUser, Depends(get_current_user)]
Files = Annotated[Storage, Depends(get_storage)]
Queue = Annotated[JobQueue, Depends(get_queue)]
Config = Annotated[IngestionConfig, Depends(get_ingestion_config)]

public = APIRouter(prefix="/borrower", tags=["borrower"])
router = APIRouter(
    prefix="/borrower",
    tags=["borrower"],
    dependencies=[Depends(require_permission(Permission.BORROWER_APPLY))],
)


class Register(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(max_length=200)
    password: str = Field(max_length=256)


class Start(BaseModel):
    kind: str


class Answers(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    term_months: int | None = Field(default=None, gt=0, le=480)
    purpose: str | None = Field(default=None, max_length=64)


class Consents(BaseModel):
    keys: list[str]


class Submit(BaseModel):
    send_anyway: bool = False


class DocumentTypeChoice(BaseModel):
    doc_type: DocumentType


class Response(BaseModel):
    accept: bool


def _fail(exc: portal.PortalError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


@public.post("/register", status_code=201, operation_id="registerBorrower")
async def register(body: Register, session: Session) -> dict[str, Any]:
    try:
        user = await portal.register(
            session, email=body.email, name=body.name, password=body.password
        )
    except portal.PortalError as exc:
        raise _fail(exc) from None
    await session.commit()
    current = CurrentUser(id=str(user.id), name=user.name, role=user.role)
    return {
        "access_token": create_access_token(current),
        "expires_in": get_auth_config().access_token_minutes * 60,
        "user": {"id": current.id, "name": current.name, "role": current.role.value},
    }


@router.get("/options", operation_id="borrowerOptions")
async def options() -> dict[str, Any]:
    config = get_portal_config()
    return {
        "products": {
            key: {"label": p.label, "currency": p.currency} for key, p in config.products.items()
        },
        "consents": [{"key": c.key, "wording": c.wording} for c in config.consents],
    }


@router.get("/applications", operation_id="listMyApplications")
async def my_applications(user: User, session: Session) -> dict[str, Any]:
    rows = await portal.applications_of(session, user)
    items = [
        await lending_views.borrower_view(session, case, application) for case, application in rows
    ]
    await session.commit()  # revised terms that ran out are closed when they are looked at
    return {"items": items}


@router.post("/applications", status_code=201, operation_id="startApplication")
async def start(body: Start, user: User, session: Session) -> dict[str, Any]:
    try:
        case = await portal.start(session, user, body.kind)
    except portal.PortalError as exc:
        raise _fail(exc) from None
    await session.commit()
    return {"id": str(case.id), "case_ref": case.case_ref}


async def _view(session: AsyncSession, user: CurrentUser, case_id: Any) -> dict[str, Any]:
    case, application = await portal.owned(session, user, case_id)
    return await lending_views.borrower_view(session, case, application)


@router.get("/applications/{case_id}", operation_id="getMyApplication")
async def get_application(case_id: CaseIdPath, user: User, session: Session) -> dict[str, Any]:
    try:
        view = await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None
    await session.commit()
    return view


@router.put("/applications/{case_id}/answers", operation_id="saveMyAnswers")
async def save_answers(
    case_id: CaseIdPath, body: Answers, user: User, session: Session
) -> dict[str, Any]:
    try:
        case, application = await portal.owned(session, user, case_id)
        await portal.save_answers(
            session,
            user,
            case,
            application,
            answers=body.answers,
            amount=body.amount,
            term_months=body.term_months,
            purpose=body.purpose,
        )
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None


@router.post("/applications/{case_id}/consents", operation_id="giveMyConsent")
async def consent(
    case_id: CaseIdPath, body: Consents, user: User, session: Session
) -> dict[str, Any]:
    try:
        case, _ = await portal.owned(session, user, case_id)
        await portal.give_consent(session, user, case, body.keys)
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None


@router.post("/applications/{case_id}/documents", status_code=202, operation_id="uploadMyDocument")
async def upload(
    case_id: CaseIdPath,
    user: User,
    session: Session,
    storage: Files,
    queue: Queue,
    config: Config,
    file: Annotated[UploadFile, File()],
    declared_type: Annotated[str, Form()] = "auto",
    replaces: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    """One file at a time. ``replaces`` sets an earlier file of this application aside."""
    try:
        case, _ = await portal.owned(session, user, case_id)
        portal.may_upload(case)
        wanted = None if declared_type == "auto" else DocumentType(declared_type)
        data = await file.read(config.max_file_bytes + 1)
        checked = document_service.validate_file(file.filename, data, config.max_file_bytes)
        if replaces:
            await portal.set_aside(session, user, case, _uuid(replaces), "")
        await portal.record_hardship_received(session, user, case)
        await document_service.upload_documents(
            session, storage, queue, user, case.id, [checked], wanted, SuppliedBy.BORROWER
        )
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None
    except ValueError:
        raise ApiError(422, "unknown_type", "Unknown document type") from None
    except document_service.UploadRejectedError as exc:
        status = 413 if exc.kind == "too_large" else 415
        raise ApiError(status, exc.kind, exc.message) from None
    except document_service.UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None


@router.put(
    "/applications/{case_id}/documents/{document_id}/type", operation_id="setMyDocumentType"
)
async def set_type(
    case_id: CaseIdPath,
    document_id: str,
    body: DocumentTypeChoice,
    user: User,
    session: Session,
    queue: Queue,
) -> dict[str, Any]:
    """The borrower says what one of their own files is, when we could not tell."""
    try:
        case, _ = await portal.owned(session, user, case_id)
        portal.may_upload(case)
        document = await portal.own_document(session, case, _uuid(document_id))
        await review_service.set_document_type(
            session, queue, user, document, body.doc_type.value, "Chosen by the borrower"
        )
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None
    except document_service.UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None


def _uuid(value: str) -> Any:
    from uuid import UUID

    try:
        return UUID(value)
    except ValueError:
        raise portal.PortalError("not_found", "Document not found", 404) from None


@router.post("/applications/{case_id}/submit", operation_id="submitMyApplication")
async def submit(
    case_id: CaseIdPath, user: User, session: Session, body: Submit | None = None
) -> dict[str, Any]:
    try:
        case, application = await portal.owned(session, user, case_id)
        await portal.submit(
            session, user, case, application, send_anyway=bool(body and body.send_anyway)
        )
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None


@router.post("/applications/{case_id}/request-answered", operation_id="answerMyRequest")
async def answered(case_id: CaseIdPath, user: User, session: Session) -> dict[str, Any]:
    try:
        case, _ = await portal.owned(session, user, case_id)
        await portal.answer_request(session, user, case)
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None


@router.post("/applications/{case_id}/withdraw", operation_id="withdrawMyApplication")
async def withdraw(case_id: CaseIdPath, user: User, session: Session) -> dict[str, Any]:
    try:
        case, _ = await portal.owned(session, user, case_id)
        await portal.withdraw(session, user, case)
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None


@router.post("/applications/{case_id}/revised-terms", operation_id="respondToRevisedTerms")
async def respond(
    case_id: CaseIdPath, body: Response, user: User, session: Session
) -> dict[str, Any]:
    try:
        case, _ = await portal.owned(session, user, case_id)
        await portal.respond_to_terms(session, user, case, accept=body.accept)
        await session.commit()
        return await _view(session, user, case_id)
    except portal.PortalError as exc:
        raise _fail(exc) from None
