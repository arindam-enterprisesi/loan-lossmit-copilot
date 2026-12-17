"""Staff: the combined dashboard, one file, and the underwriting actions on it."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import jobs as agent_jobs
from app.api.deps import (
    CaseIdPath,
    case_not_found,
    get_current_user,
    require_may_change,
    require_permission,
)
from app.api.errors import ApiError
from app.db.enums import CheckKind, CheckResult, ConditionDecision, Outcome, Permission, Product
from app.db.models import Case
from app.db.session import get_session
from app.services import cases as case_service
from app.services import lending_views, loan_match, pl_memo, pl_underwriting, portal
from app.services.documents import UploadFailedError
from app.services.queue import JobQueue, get_queue
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/lending",
    tags=["lending"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)
Session = Annotated[AsyncSession, Depends(get_session)]
User = Annotated[CurrentUser, Depends(get_current_user)]
Reviewer = Annotated[CurrentUser, Depends(require_permission(Permission.UNDERWRITING_REVIEW))]


class Check(BaseModel):
    kind: CheckKind
    result: CheckResult
    note: str = Field(max_length=2000)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class RaiseException(BaseModel):
    rule_id: str
    reason: str = Field(max_length=2000)
    compensating_factors: str = Field(max_length=2000)
    expires_on: date | None = None


class ReviewException(BaseModel):
    returned: bool = False
    reason: str | None = Field(default=None, max_length=2000)


class Text(BaseModel):
    text: str = Field(max_length=2000)


class Terms(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    term_months: int = Field(gt=0, le=480)


class SignOffIn(BaseModel):
    returned: bool = False
    note: str | None = Field(default=None, max_length=2000)


class PointIn(BaseModel):
    key: str = Field(max_length=120)
    note: str = Field(max_length=2000)


class DebtIn(BaseModel):
    key: str = Field(max_length=120)
    paid_off: bool
    note: str = Field(max_length=2000)


Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class DeclaredDebt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=40)
    monthly_payment: Money
    balance: Money


class AnswerChanges(BaseModel):
    """The answers staff may correct. The amount and term asked for are not among them."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    date_of_birth: date | None = None
    national_id_number: str | None = Field(default=None, min_length=1, max_length=40)
    address: str | None = Field(default=None, min_length=1, max_length=300)
    resident: bool | None = None
    employer_name: str | None = Field(default=None, min_length=1, max_length=200)
    employment_type: (
        Literal["permanent", "temporary", "probation", "self_employed", "retired"] | None
    ) = None
    employment_start_date: date | None = None
    household_size: int | None = Field(default=None, ge=1, le=30)
    monthly_gross_income: Money | None = None
    monthly_net_income: Money | None = None
    monthly_other_income: Money | None = None
    housing_cost: Money | None = None
    living_costs: Money | None = None
    debts: list[DeclaredDebt] | None = Field(default=None, max_length=30)
    politically_exposed: bool | None = None


class CorrectionIn(BaseModel):
    changes: AnswerChanges
    reason: str = Field(max_length=2000)


class ConditionIn(BaseModel):
    decision: ConditionDecision
    text: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=2000)


class LoanMatchIn(BaseModel):
    loan_number: str | None = Field(default=None, max_length=32)


class OutcomeIn(BaseModel):
    outcome: Outcome
    reasons: str = Field(max_length=4000)


async def _case(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> Case:
    view = await case_service.get_case(session, user.role, case_id, case_service.ANY_PRODUCT)
    if view is None:
        raise case_not_found()
    return view.case


async def _personal(session: AsyncSession, user: CurrentUser, case_id: uuid.UUID) -> Case:
    case = await _case(session, user, case_id)
    if case.product != Product.PERSONAL_LOAN:
        raise case_not_found()
    return case


async def _act(
    session: AsyncSession, user: CurrentUser, case: Case, action: Callable[[], Awaitable[Any]]
) -> dict[str, Any]:
    """Run one action, commit it and return the file as it now is."""
    try:
        await action()
        await session.commit()
    except (pl_underwriting.UnderwritingError, portal.PortalError) as exc:
        await session.rollback()
        raise ApiError(exc.status, exc.code, exc.message) from None
    await session.refresh(case)
    file = await lending_views.staff_file(session, user, case)
    await session.commit()
    return file


@router.get("/dashboard", operation_id="getLendingDashboard")
async def dashboard(session: Session) -> dict[str, Any]:
    return await lending_views.dashboard(session)


@router.get("/cases", operation_id="listLendingCases")
async def cases(session: Session, product: Product | None = None) -> dict[str, Any]:
    items = await lending_views.staff_cases(session)
    if product is not None:
        items = [i for i in items if i["product"] == product.value]
    return {"items": items}


@router.get("/cases/{case_id}", operation_id="getLendingFile")
async def get_file(case_id: CaseIdPath, user: User, session: Session) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    file = await lending_views.staff_file(session, user, case)
    await session.commit()  # the checks may have been rerun
    return file


@router.post("/cases/{case_id}/checks", operation_id="recordVerificationCheck")
async def record_check(
    case_id: CaseIdPath, body: Check, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.record_check(
            session, user, case, body.kind, body.result, body.note, body.amount
        ),
    )


@router.post("/cases/{case_id}/exceptions", operation_id="raisePolicyException")
async def raise_exception(
    case_id: CaseIdPath, body: RaiseException, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.raise_exception(
            session,
            user,
            case,
            rule_id=body.rule_id,
            reason=body.reason,
            compensating_factors=body.compensating_factors,
            expires_on=body.expires_on,
        ),
    )


@router.post(
    "/cases/{case_id}/exceptions/{exception_id}/review", operation_id="reviewPolicyException"
)
async def review_exception(
    case_id: CaseIdPath,
    exception_id: uuid.UUID,
    body: ReviewException,
    user: Reviewer,
    session: Session,
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.review_exception(
            session, user, case, exception_id, returned=body.returned, reason=body.reason
        ),
    )


@router.post("/cases/{case_id}/information-request", operation_id="requestInformation")
async def request_information(
    case_id: CaseIdPath, body: Text, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.request_information(session, user, case, body.text),
    )


@router.post("/cases/{case_id}/information-request/cancel", operation_id="cancelInformationRequest")
async def cancel_request(case_id: CaseIdPath, user: Reviewer, session: Session) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    return await _act(
        session, user, case, lambda: pl_underwriting.cancel_request(session, user, case)
    )


@router.post("/cases/{case_id}/messages", operation_id="releaseBorrowerMessage")
async def release_message(
    case_id: CaseIdPath, body: Text, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.release_message(session, user, case, body.text),
    )


@router.post("/cases/{case_id}/terms/simulate", operation_id="simulateTerms")
async def simulate(
    case_id: CaseIdPath, body: Terms, user: Reviewer, session: Session
) -> dict[str, Any]:
    """The checks on other terms, beside the current ones. Nothing about the file changes."""
    case = await _personal(session, user, case_id)
    try:
        current = await pl_underwriting.refresh(session, case)
        other = await pl_underwriting.simulate(session, user, case, body.amount, body.term_months)
        blockers = await pl_underwriting.send_blockers(session, case, other.evaluation)
    except pl_underwriting.UnderwritingError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    await session.commit()

    def side(assessment: pl_underwriting.Assessment) -> dict[str, Any]:
        result = assessment.evaluation
        return {
            "amount": str(assessment.facts.inputs.amount if assessment is current else body.amount),
            "term_months": assessment.facts.inputs.term_months
            if assessment is current
            else body.term_months,
            "lane": result.lane.value,
            "figures": [f.to_json() for f in result.figures],
            "rules": [r.to_view() for r in result.results],
        }

    return {"current": side(current), "proposed": side(other), "blockers": blockers}


@router.post("/cases/{case_id}/terms/send", operation_id="sendRevisedTerms")
async def send_terms(
    case_id: CaseIdPath, body: Terms, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.send_terms(session, user, case, body.amount, body.term_months),
    )


@router.post("/cases/{case_id}/terms/withdraw", operation_id="withdrawRevisedTerms")
async def withdraw_terms(case_id: CaseIdPath, user: Reviewer, session: Session) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session, user, case, lambda: pl_underwriting.withdraw_terms(session, user, case)
    )


@router.post("/cases/{case_id}/memo", operation_id="draftCreditMemo")
async def draft_memo(
    case_id: CaseIdPath,
    user: Reviewer,
    session: Session,
    queue: Annotated[JobQueue, Depends(get_queue)],
    use_model_routing: bool | None = None,
) -> dict[str, Any]:
    """Start the underwriting copilot. The memo is on the file when its job ends."""
    case = await _personal(session, user, case_id)

    async def ready() -> None:  # refused if locked; the checks are current before the job reads
        pl_underwriting.require_unlocked(case)
        await pl_underwriting.refresh(session, case)

    await _act(session, user, case, ready)
    try:
        await agent_jobs.start_agents(
            session,
            queue,
            user,
            case.id,
            "personal_loan",
            use_model_routing=use_model_routing,
        )
    except UploadFailedError as exc:
        raise ApiError(503, exc.kind, exc.message) from None
    await session.refresh(case)
    file = await lending_views.staff_file(session, user, case)
    await session.commit()
    return file


@router.post("/cases/{case_id}/memo/conditions", operation_id="addMemoCondition")
async def add_condition(
    case_id: CaseIdPath, body: Text, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session, user, case, lambda: pl_memo.add_condition(session, user, case, body.text)
    )


@router.post("/cases/{case_id}/memo/conditions/{condition_id}", operation_id="decideMemoCondition")
async def decide_condition(
    case_id: CaseIdPath,
    condition_id: uuid.UUID,
    body: ConditionIn,
    user: Reviewer,
    session: Session,
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_memo.decide_condition(
            session,
            user,
            case,
            condition_id,
            decision=body.decision,
            text=body.text,
            reason=body.reason,
        ),
    )


@router.post("/cases/{case_id}/memo/conditions/{condition_id}/met", operation_id="markConditionMet")
async def condition_met(
    case_id: CaseIdPath,
    condition_id: uuid.UUID,
    body: Text,
    user: Reviewer,
    session: Session,
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.mark_condition_met(session, user, case, condition_id, body.text),
    )


@router.post("/cases/{case_id}/points", operation_id="noteReviewPoint")
async def look_at(
    case_id: CaseIdPath, body: PointIn, user: Reviewer, session: Session
) -> dict[str, Any]:
    """Note that a mismatch or a "for review" result was looked at."""
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.look_at(session, user, case, body.key, body.note),
    )


@router.post("/cases/{case_id}/debts", operation_id="markDebtPaidOff")
async def paid_off(
    case_id: CaseIdPath, body: DebtIn, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.mark_paid_off(
            session, user, case, body.key, body.paid_off, body.note
        ),
    )


@router.post("/cases/{case_id}/answers", operation_id="correctAnswers")
async def correct_answers(
    case_id: CaseIdPath, body: CorrectionIn, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    changes = body.changes.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.correct_answers(session, user, case, changes, body.reason),
    )


@router.post("/cases/{case_id}/memo/sign-off", operation_id="signOffCreditMemo")
async def sign_off(
    case_id: CaseIdPath, body: SignOffIn, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _personal(session, user, case_id)
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.sign_off_memo(
            session, user, case, returned=body.returned, note=body.note
        ),
    )


@router.post("/cases/{case_id}/outcome", operation_id="recordOutcome")
async def record_outcome(
    case_id: CaseIdPath, body: OutcomeIn, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    if case.pillar.value != "underwriting":
        raise case_not_found()  # loss mitigation records no such outcome
    return await _act(
        session,
        user,
        case,
        lambda: pl_underwriting.record_outcome(session, user, case, body.outcome, body.reasons),
    )


@router.post("/cases/{case_id}/reopen", operation_id="reopenFile")
async def reopen(
    case_id: CaseIdPath, body: Text, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _case(session, user, case_id)
    return await _act(
        session, user, case, lambda: pl_underwriting.reopen(session, user, case, body.text)
    )


@router.post("/cases/{case_id}/documents/{document_id}/set-aside", operation_id="setAsideDocument")
async def set_aside(
    case_id: CaseIdPath, document_id: uuid.UUID, body: Text, user: Reviewer, session: Session
) -> dict[str, Any]:
    case = await _case(session, user, case_id)

    async def action() -> None:
        # Locked files, and a hardship case waiting for its second review, refuse this.
        await require_may_change(session, case.id, user)
        if not body.text.strip():
            raise portal.PortalError("reason_required", "Say why it is set aside.", 422)
        await portal.set_aside(session, user, case, document_id, body.text)

    return await _act(session, user, case, action)


@router.post("/cases/{case_id}/loan-match/confirm", operation_id="confirmLoanMatch")
async def confirm_loan_match(
    case_id: CaseIdPath,
    body: LoanMatchIn,
    user: Annotated[CurrentUser, Depends(require_permission(Permission.LOSS_MITIGATION_ACT))],
    session: Session,
    queue: Annotated[JobQueue, Depends(get_queue)],
) -> dict[str, Any]:
    """Attach the loan to a hardship case and start the loss mitigation pipeline."""
    case = await _case(session, user, case_id)
    await require_may_change(session, case.id, user)
    try:
        await loan_match.confirm(session, user, case, body.loan_number)
    except portal.PortalError as exc:
        await session.rollback()
        raise ApiError(exc.status, exc.code, exc.message) from None
    await agent_jobs.start_pipeline(session, queue, user, case.id)
    await session.refresh(case)
    file = await lending_views.staff_file(session, user, case)
    await session.commit()
    return file
