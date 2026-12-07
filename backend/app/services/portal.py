"""The borrower's side: sign up, apply, upload, submit, answer. A borrower reaches only their
own application, and is never shown flags, scores, ratios, policy results or AI text.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import (
    CaseEventKind,
    CaseSource,
    CaseStatus,
    DocumentStatus,
    EmploymentType,
    Market,
    Pillar,
    Product,
    ProposalStatus,
    RequestStatus,
    Role,
    SuppliedBy,
)
from app.db.models import (
    Application,
    ApplicationConsent,
    ApplicationVersion,
    BorrowerMessage,
    Case,
    CaseEvent,
    Document,
    InformationRequest,
    LoanMatchRequest,
    LoanTermProposal,
    ServicingAccount,
    User,
)
from app.services import (
    audit,
    case_participants,
    case_status,
    intake_checks,
    pl_inputs,
    pl_underwriting,
)
from app.services.analysis_config import get_analysis_config
from app.services.cases import next_case_ref
from app.services.completeness_runs import run_completeness
from app.services.portal_config import get_portal_config
from app.services.security import CurrentUser, hash_password

logger = logging.getLogger(__name__)

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8
MORTGAGE_CHECKLIST = "pillar1-wage-earner@1"
KINDS = ("personal_loan", "mortgage", "hardship")

# What must be answered before an application can be submitted.
REQUIRED: dict[str, tuple[str, ...]] = {
    "personal_loan": (
        "full_name",
        "date_of_birth",
        "national_id_number",
        "address",
        "resident",
        "employer_name",
        "employment_type",
        "employment_start_date",
        "household_size",
        "monthly_gross_income",
        "monthly_net_income",
        "housing_cost",
        "politically_exposed",
    ),
    "mortgage": (
        "full_name",
        "date_of_birth",
        "address",
        "employer_name",
        "employment_start_date",
        "monthly_gross_income",
        "property_value",
    ),
    "hardship": ("full_name", "what_happened", "monthly_income", "monthly_expenses"),
}


class PortalError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def kind_of(case: Case) -> str:
    if case.pillar == Pillar.LOSS_MITIGATION:
        return "hardship"
    return case.product.value


async def register(session: AsyncSession, *, email: str, name: str, password: str) -> User:
    address = email.strip().lower()
    if not EMAIL.match(address) or len(address) > 254:
        raise PortalError("invalid_email", "Enter a valid email address.", 422)
    if len(password) < MIN_PASSWORD:
        raise PortalError(
            "weak_password", f"Use at least {MIN_PASSWORD} characters for the password.", 422
        )
    if not name.strip():
        raise PortalError("name_required", "Enter your name.", 422)
    user = User(
        username=address,
        email=address,
        name=name.strip()[:200],
        role=Role.BORROWER,
        password_hash=hash_password(password),
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise PortalError("account_exists", "An account with this email already exists.") from None
    await audit.record(
        session,
        actor_id=user.id,
        role="borrower",
        action="borrower.registered",
        entity_type="user",
        entity_id=user.id,
    )
    return user


async def applications_of(
    session: AsyncSession, user: CurrentUser
) -> list[tuple[Case, Application]]:
    rows = await session.execute(
        sa.select(Case, Application)
        .join(Application, Application.case_id == Case.id)
        .where(Application.borrower_user_id == uuid.UUID(user.id))
        .order_by(Case.created_at.desc())
    )
    return [(case, application) for case, application in rows.all()]


async def owned(
    session: AsyncSession, user: CurrentUser, case_id: uuid.UUID
) -> tuple[Case, Application]:
    """The borrower's own application. Anything else is "not found", never "not yours"."""
    row = (
        await session.execute(
            sa.select(Case, Application)
            .join(Application, Application.case_id == Case.id)
            .where(Case.id == case_id, Application.borrower_user_id == uuid.UUID(user.id))
        )
    ).one_or_none()
    if row is None:
        raise PortalError("not_found", "Application not found", 404)
    return row[0], row[1]


async def start(session: AsyncSession, user: CurrentUser, kind: str) -> Case:
    if kind not in KINDS:
        raise PortalError("unknown_product", "Choose what you want to apply for.", 422)
    product = Product.PERSONAL_LOAN if kind == "personal_loan" else Product.MORTGAGE
    pillar = Pillar.LOSS_MITIGATION if kind == "hardship" else Pillar.UNDERWRITING
    # A hardship case has no closing step, so the one-open rule is for applications only.
    unfinished = next(
        (
            case
            for case, _ in await applications_of(session, user)
            if kind != "hardship"
            and kind_of(case) == kind
            and case.status not in (CaseStatus.OUTCOME_RECORDED, CaseStatus.WITHDRAWN)
        ),
        None,
    )
    if unfinished is not None:
        raise PortalError(
            "already_open",
            f"You already have one of these open ({unfinished.case_ref}). Continue that one.",
        )
    label = get_portal_config().products[kind].label
    case = Case(
        title=f"{user.name} — {label}"[:200],
        pillar=pillar,
        product=product,
        market=Market.BARBADOS if product == Product.PERSONAL_LOAN else Market.US,
        source=CaseSource.BORROWER,
        status=CaseStatus.DRAFT,
        case_ref=await next_case_ref(session, pillar, product),
        reference_date=datetime.now(UTC).date(),
        created_by=uuid.UUID(user.id),
    )
    session.add(case)
    await session.flush()
    session.add(
        Application(
            case_id=case.id,
            borrower_user_id=uuid.UUID(user.id),
            product=product,
            currency_code=get_portal_config().products[kind].currency,
        )
    )
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role="borrower",
        action="application.started",
        entity_type="case",
        entity_id=case.id,
        case_id=case.id,
        after={"kind": kind},
    )
    await session.flush()
    return case


def _editable(case: Case) -> None:
    if case.status != CaseStatus.DRAFT:
        raise PortalError("already_submitted", "This application has been submitted.")


async def save_answers(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    application: Application,
    *,
    answers: dict[str, Any],
    amount: Decimal | None,
    term_months: int | None,
    purpose: str | None,
) -> int:
    """A new version each time: earlier answers are never overwritten."""
    _editable(case)
    version, previous = await pl_inputs.latest_answers(session, case.id)
    merged = {**previous, **answers}
    session.add(
        ApplicationVersion(
            case_id=case.id, version=version + 1, answers=merged, created_by=uuid.UUID(user.id)
        )
    )
    application.amount = amount if amount is not None else application.amount
    application.term_months = term_months or application.term_months
    application.purpose = purpose or application.purpose
    if kind_of(case) == "hardship":
        await _match_quietly(session, case, merged)
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role="borrower",
        action="application.saved",
        entity_type="case",
        entity_id=case.id,
        case_id=case.id,
        after={"version": version + 1},
    )
    await session.flush()
    return version + 1


async def _match_quietly(session: AsyncSession, case: Case, answers: dict[str, Any]) -> None:
    """Find the loan from what the borrower gave. Nothing about the result is told to them, and
    nothing is attached until a person confirms it."""
    number = str(answers.get("loan_number") or "").strip()
    born, postal = answers.get("date_of_birth"), str(answers.get("postal_code") or "").strip()
    if not (number and born and postal):
        return
    try:
        born_on = date.fromisoformat(str(born))
    except ValueError:
        return
    row = await session.scalar(
        sa.select(LoanMatchRequest).where(LoanMatchRequest.case_id == case.id)
    )
    if row is not None and row.confirmed_by is not None:
        return
    account = await session.scalar(
        sa.select(ServicingAccount).where(
            ServicingAccount.loan_number == number,
            ServicingAccount.date_of_birth == born_on,
            ServicingAccount.postal_code == postal,
        )
    )
    if row is None:
        row = LoanMatchRequest(
            case_id=case.id, loan_number=number, date_of_birth=born_on, postal_code=postal
        )
        session.add(row)
    row.loan_number, row.date_of_birth, row.postal_code = number, born_on, postal
    row.account_id = account.id if account else None


async def consents_of(session: AsyncSession, case_id: uuid.UUID) -> set[str]:
    rows = await session.scalars(
        sa.select(ApplicationConsent.consent_key).where(ApplicationConsent.case_id == case_id)
    )
    return set(rows)


async def give_consent(
    session: AsyncSession, user: CurrentUser, case: Case, keys: list[str]
) -> None:
    _editable(case)
    config = get_portal_config()
    given = await consents_of(session, case.id)
    for consent in config.consents:
        if consent.key in keys and consent.key not in given:
            session.add(
                ApplicationConsent(
                    case_id=case.id,
                    consent_key=consent.key,
                    wording=consent.wording,
                    wording_version=config.version,
                    accepted_by=uuid.UUID(user.id),
                )
            )
    await session.flush()


def may_upload(case: Case) -> None:
    allowed = {CaseStatus.DRAFT, CaseStatus.MORE_INFORMATION_NEEDED}
    if kind_of(case) == "hardship":
        allowed = set(CaseStatus) - {CaseStatus.OUTCOME_RECORDED, CaseStatus.WITHDRAWN}
    if case.status not in allowed:
        raise PortalError("not_now", "Documents cannot be added at this stage.")


async def record_hardship_received(session: AsyncSession, user: CurrentUser, case: Case) -> None:
    """A hardship request counts as received at the first upload, and the clock starts."""
    if kind_of(case) != "hardship":
        return
    exists = await session.scalar(
        sa.select(CaseEvent.id).where(
            CaseEvent.case_id == case.id, CaseEvent.kind == CaseEventKind.APPLICATION_RECEIVED
        )
    )
    if exists is None:
        session.add(
            CaseEvent(
                case_id=case.id,
                kind=CaseEventKind.APPLICATION_RECEIVED,
                event_date=datetime.now(UTC).date(),
                recorded_by=uuid.UUID(user.id),
            )
        )
        case.last_activity_at = datetime.now(UTC)
        await session.flush()


async def own_document(session: AsyncSession, case: Case, document_id: uuid.UUID) -> Document:
    """A file the borrower sent themselves; one the bank added is not theirs to change."""
    document = await session.scalar(
        sa.select(Document).where(
            Document.id == document_id,
            Document.case_id == case.id,
            Document.supplied_by == SuppliedBy.BORROWER,
        )
    )
    if document is None:
        raise PortalError("not_found", "Document not found", 404)
    if document.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING):
        raise PortalError("still_reading", "This file is still being read. Try again shortly.")
    return document


async def set_aside(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    document_id: uuid.UUID,
    reason: str,
) -> Document:
    """Leave a wrong file out of every check. It is kept, never deleted."""
    document = await session.scalar(
        sa.select(Document).where(Document.id == document_id, Document.case_id == case.id)
    )
    if document is None:
        raise PortalError("not_found", "Document not found", 404)
    if document.status == DocumentStatus.PROCESSING:
        raise PortalError("still_reading", "This file is still being read. Try again shortly.")
    document.set_aside_at = datetime.now(UTC)
    document.set_aside_by = uuid.UUID(user.id)
    document.set_aside_reason = reason.strip() or "Replaced by the borrower"
    case.last_activity_at = datetime.now(UTC)
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="document.set_aside",
        entity_type="document",
        entity_id=document.id,
        case_id=case.id,
        reason=document.set_aside_reason,
    )
    await session.flush()
    return document


async def missing_to_submit(
    session: AsyncSession, case: Case, application: Application
) -> list[str]:
    kind = kind_of(case)
    _, answers = await pl_inputs.latest_answers(session, case.id)
    missing = [name.replace("_", " ") for name in REQUIRED[kind] if answers.get(name) in (None, "")]
    if kind != "hardship":
        if application.amount is None:
            missing.append("loan amount")
        if kind == "personal_loan" and application.term_months is None:
            missing.append("term")
        if application.purpose is None:
            missing.append("purpose")
    given = await consents_of(session, case.id)
    missing += [
        f"consent: {c.key.replace('_', ' ')}"
        for c in get_portal_config().consents
        if c.key not in given
    ]
    if kind == "hardship":
        if not await pl_inputs.documents_in_use(session, case.id):
            missing.append("at least one document")
        return missing
    intake = await intake_of(session, case)
    missing += [spec.label for spec in intake.missing]
    if intake.reading:
        missing.append("a file is still being read")
    return missing


async def intake_of(session: AsyncSession, case: Case) -> intake_checks.Intake:
    """What the borrower's files look like today (app.services.intake_checks)."""
    _, answers = await pl_inputs.latest_answers(session, case.id)
    return await intake_checks.assess(
        session,
        case,
        kind_of(case),
        await pl_inputs.documents_in_use(session, case.id),
        answers,
        mortgage_checklist=MORTGAGE_CHECKLIST,
        today=datetime.now(UTC).date(),
    )


async def _after_checks_status(session: AsyncSession, case: Case) -> CaseStatus:
    documents = await pl_inputs.documents_in_use(session, case.id)
    reading = any(
        d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING) for d in documents
    )
    return CaseStatus.CHECKING_DOCUMENTS if reading else CaseStatus.WITH_OUR_TEAM


async def _run_checks(session: AsyncSession, case: Case) -> None:
    """What code can do by itself once an application is in."""
    if case.product == Product.PERSONAL_LOAN:
        await pl_underwriting.refresh(session, case)


async def submit(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    application: Application,
    *,
    send_anyway: bool = False,
) -> None:
    _editable(case)
    missing = await missing_to_submit(session, case, application)
    if missing:
        raise PortalError("incomplete", f"Still needed: {', '.join(missing)}.", 422)
    warnings = (await intake_of(session, case)).warnings
    if warnings and not send_anyway:
        raise PortalError(
            "check_documents",
            " ".join(w.message for w in warnings) + ' Tick "Send anyway" to send it as it is.',
            422,
        )
    if warnings:
        await audit.record(
            session,
            actor_id=uuid.UUID(user.id),
            role="borrower",
            action="application.sent_with_warnings",
            entity_type="case",
            entity_id=case.id,
            case_id=case.id,
            after={"warnings": [w.key for w in warnings]},
        )
    _, answers = await pl_inputs.latest_answers(session, case.id)
    names = [str(answers["full_name"]).strip()[:200]]
    case.borrower_names = names
    case.employment_type = (
        EmploymentType.SELF_EMPLOYED
        if answers.get("employment_type") == "self_employed"
        else EmploymentType.RETIRED
        if answers.get("employment_type") == "retired"
        else EmploymentType.WAGE_EARNER
    )
    case.reference_date = datetime.now(UTC).date()
    application.submitted_at = datetime.now(UTC)
    await case_participants.sync_participants(session, case, names)
    actor = uuid.UUID(user.id)
    await case_status.move(session, case, CaseStatus.SUBMITTED, actor_id=actor, role="borrower")
    await case_status.move(
        session, case, await _after_checks_status(session, case), actor_id=None, role="system"
    )
    await _run_checks(session, case)
    await session.flush()


async def answer_request(session: AsyncSession, user: CurrentUser, case: Case) -> None:
    """The borrower says they have sent what was asked for."""
    row = await session.scalar(
        sa.select(InformationRequest).where(
            InformationRequest.case_id == case.id,
            InformationRequest.status == RequestStatus.OPEN,
        )
    )
    if row is None:
        raise PortalError("no_request", "Nothing is being asked for at the moment.")
    actor = uuid.UUID(user.id)
    row.status, row.closed_by, row.closed_at = RequestStatus.CLOSED, actor, datetime.now(UTC)
    await case_status.move(
        session, case, await _after_checks_status(session, case), actor_id=actor, role="borrower"
    )
    await _run_checks(session, case)


async def respond_to_terms(
    session: AsyncSession, user: CurrentUser, case: Case, *, accept: bool
) -> LoanTermProposal:
    """The borrower's answer to revised terms. It is not an outcome."""
    await pl_underwriting.expire_terms(session, case)
    row = await session.scalar(
        sa.select(LoanTermProposal).where(
            LoanTermProposal.case_id == case.id, LoanTermProposal.status == ProposalStatus.SENT
        )
    )
    if row is None:
        raise PortalError("no_terms", "There are no revised terms to answer.")
    actor = uuid.UUID(user.id)
    row.status = ProposalStatus.ACCEPTED if accept else ProposalStatus.NOT_ACCEPTED
    row.responded_at = datetime.now(UTC)
    await case_status.move(session, case, CaseStatus.WITH_OUR_TEAM, actor_id=actor, role="borrower")
    await audit.record(
        session,
        actor_id=actor,
        role="borrower",
        action=f"terms.{row.status.value}",
        entity_type="loan_term_proposal",
        entity_id=row.id,
        case_id=case.id,
    )
    await session.flush()
    await _run_checks(session, case)  # on the accepted terms, so a new memo is needed
    return row


async def withdraw(session: AsyncSession, user: CurrentUser, case: Case) -> None:
    """The borrower stops their own loan application. The file is kept and closed to changes."""
    if kind_of(case) == "hardship":
        raise PortalError("not_here", "To stop a request for help, please contact us.")
    if case.status in (CaseStatus.DRAFT, CaseStatus.OUTCOME_RECORDED, CaseStatus.WITHDRAWN):
        raise PortalError("not_now", "This application cannot be withdrawn at this stage.")
    actor = uuid.UUID(user.id)
    now = datetime.now(UTC)
    request = await session.scalar(
        sa.select(InformationRequest).where(
            InformationRequest.case_id == case.id,
            InformationRequest.status == RequestStatus.OPEN,
        )
    )
    if request is not None:
        request.status, request.closed_by, request.closed_at = RequestStatus.CANCELLED, actor, now
    sent = await session.scalar(
        sa.select(LoanTermProposal).where(
            LoanTermProposal.case_id == case.id, LoanTermProposal.status == ProposalStatus.SENT
        )
    )
    if sent is not None:
        sent.status, sent.responded_at = ProposalStatus.WITHDRAWN, now
    await case_status.move(session, case, CaseStatus.WITHDRAWN, actor_id=actor, role="borrower")


async def messages_of(session: AsyncSession, case_id: uuid.UUID) -> list[BorrowerMessage]:
    rows = await session.scalars(
        sa.select(BorrowerMessage)
        .where(BorrowerMessage.case_id == case_id)
        .order_by(BorrowerMessage.created_at)
    )
    return list(rows)


async def documents_processed(
    factory: async_sessionmaker[AsyncSession], document_ids: list[uuid.UUID]
) -> None:
    """Called by the worker when reading ends: move on and rerun the checks. A failure here is
    logged and never fails the reading job; staff can run the checks again from the file."""
    try:
        async with factory() as session:
            case_ids = set(
                await session.scalars(
                    sa.select(Document.case_id).where(Document.id.in_(document_ids))
                )
            )
            for case_id in case_ids:
                case = await session.get(Case, case_id)
                if case is None or case.source != CaseSource.BORROWER:
                    continue
                if case.status in (CaseStatus.DRAFT, CaseStatus.WITHDRAWN):
                    continue
                if case.status == CaseStatus.CHECKING_DOCUMENTS:
                    await case_status.move(
                        session,
                        case,
                        await _after_checks_status(session, case),
                        actor_id=None,
                        role="system",
                    )
                if kind_of(case) == "personal_loan":
                    await _run_checks(session, case)
                elif kind_of(case) == "mortgage" and case.borrower_names:
                    await run_completeness(
                        session, None, case, MORTGAGE_CHECKLIST, get_analysis_config()
                    )
            await session.commit()
    except Exception as exc:
        logger.warning("checks after reading failed: %s", type(exc).__name__)
