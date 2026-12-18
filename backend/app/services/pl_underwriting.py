"""Personal loan underwriting for staff: checks, exceptions, requests, revised terms, memo
sign-off and the outcome a person records (docs/product-plan.md 4.2 and 4.2a).

Nothing here decides or suggests an outcome. A record is added, never overwritten, and every
action is audited. Functions flush; the caller commits.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    CaseStatus,
    CheckKind,
    CheckResult,
    ConditionDecision,
    EvaluationMode,
    ExceptionStatus,
    FileNoteKind,
    Market,
    Outcome,
    Product,
    ProposalStatus,
    ReportKind,
    ReportStatus,
    RequestStatus,
    SignOffOutcome,
    SignOffStage,
)
from app.db.models import (
    Application,
    ApplicationOutcome,
    ApplicationVersion,
    BorrowerMessage,
    Case,
    FileNote,
    InformationRequest,
    LoanTermProposal,
    PolicyEvaluation,
    PolicyException,
    Report,
    ReviewCondition,
    SignOff,
    VerificationCheck,
)
from app.llm.checks import decision_words
from app.services import audit, case_status, pl_inputs
from app.services.credit_policy import get_pack
from app.services.personal_loan import CANNOT_CHECK, REVIEW, WITHIN, Evaluation, Inputs, evaluate
from app.services.security import CurrentUser

TERMS = ("amount", "term_months")
ZERO = Decimal(0)


class UnderwritingError(Exception):
    """An action that cannot be honoured. ``status`` and ``code`` are for the API."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class Assessment:
    row: PolicyEvaluation
    facts: pl_inputs.FileFacts
    evaluation: Evaluation


def _actor(user: CurrentUser) -> uuid.UUID:
    return uuid.UUID(user.id)


async def _log(
    session: AsyncSession,
    user: CurrentUser,
    case_id: uuid.UUID,
    action: str,
    entity: str,
    entity_id: uuid.UUID,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    await audit.record(
        session,
        actor_id=_actor(user),
        role=user.role.value,
        action=action,
        entity_type=entity,
        entity_id=entity_id,
        case_id=case_id,
        after=after,
        reason=reason,
    )
    await session.execute(
        sa.update(Case).where(Case.id == case_id).values(last_activity_at=datetime.now(UTC))
    )


def require_unlocked(case: Case) -> None:
    if case.status == CaseStatus.WITHDRAWN:
        raise UnderwritingError("file_locked", "The borrower withdrew this application.")
    if case.status == CaseStatus.OUTCOME_RECORDED:
        raise UnderwritingError(
            "file_locked", "An outcome is recorded. Reopen the file to change it."
        )


def check_wording(text: str) -> str:
    """Text a person writes for the borrower or the file must not state a decision (rule 3)."""
    cleaned = text.strip()
    if not cleaned:
        raise UnderwritingError("text_required", "Write something first.", 422)
    found = decision_words(cleaned)
    if found:
        raise UnderwritingError(
            "decision_wording",
            f"Please reword: {', '.join(found)} reads as a decision.",
            422,
        )
    return cleaned


# --- the checks -----------------------------------------------------------------------------


async def latest_evaluation(session: AsyncSession, case_id: uuid.UUID) -> PolicyEvaluation | None:
    return await session.scalar(
        sa.select(PolicyEvaluation)
        .where(PolicyEvaluation.case_id == case_id, PolicyEvaluation.mode == EvaluationMode.LIVE)
        .order_by(PolicyEvaluation.created_at.desc())
        .limit(1)
    )


def _row(
    case_id: uuid.UUID,
    mode: EvaluationMode,
    inputs: Inputs,
    result: Evaluation,
    sources: dict[str, Any],
    actor: uuid.UUID | None,
    extra: dict[str, Any] | None = None,
) -> PolicyEvaluation:
    pack = get_pack()
    return PolicyEvaluation(
        case_id=case_id,
        mode=mode,
        pack_version=pack.version,
        pack_hash=pack.content_hash,
        inputs={**inputs.to_json(), "sources": sources, **(extra or {})},
        results=[r.to_json() for r in result.results],
        figures=[f.to_json() for f in result.figures],
        lane=result.lane,
        created_by=actor,
    )


async def refresh(session: AsyncSession, case: Case) -> Assessment:
    """Run the checks on the file as it is now. A new row is stored only when something changed,
    so the same call serves "on submit", "after a correction" and "when someone looks"."""
    facts = await pl_inputs.gather(session, case)
    result = evaluate(get_pack(), facts.inputs)
    previous = await latest_evaluation(session, case.id)
    compared = [[c["key"], c["declared"], c["documented"], c["status"]] for c in facts.comparisons]
    wanted = {**facts.inputs.to_json(), "sources": facts.sources, "compared": compared}
    if (
        previous is not None
        and previous.inputs == wanted
        and previous.pack_hash == get_pack().content_hash
    ):
        return Assessment(previous, facts, result)
    row = _row(
        case.id,
        EvaluationMode.LIVE,
        facts.inputs,
        result,
        facts.sources,
        None,
        {"compared": compared},
    )
    session.add(row)
    if previous is not None and _beyond_terms(previous.inputs) != _beyond_terms(wanted):
        await session.execute(
            sa.update(LoanTermProposal)
            .where(
                LoanTermProposal.case_id == case.id,
                LoanTermProposal.status.in_([ProposalStatus.SENT, ProposalStatus.ACCEPTED]),
            )
            .values(inputs_changed=True)
        )
    await session.flush()
    return Assessment(row, facts, result)


def _beyond_terms(inputs: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in inputs.items()
        if k not in (*TERMS, "sources", "compared", "reference_date")
    }


# --- what a person records ------------------------------------------------------------------


async def record_check(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    kind: CheckKind,
    result: CheckResult,
    note: str,
    amount: Decimal | None = None,
) -> VerificationCheck:
    require_unlocked(case)
    if not note.strip():
        raise UnderwritingError("note_required", "Say what you relied on.", 422)
    row = VerificationCheck(
        case_id=case.id,
        kind=kind,
        result=result,
        note=note.strip(),
        amount=amount,
        currency_code="BBD",
        recorded_by=_actor(user),
    )
    session.add(row)
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        "check.recorded",
        "verification_check",
        row.id,
        {"kind": kind.value, "result": result.value},
    )
    return row


async def raise_exception(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    *,
    rule_id: str,
    reason: str,
    compensating_factors: str,
    expires_on: date | None,
) -> PolicyException:
    require_unlocked(case)
    assessment = await refresh(session, case)
    if rule_id not in {r.rule_id for r in assessment.evaluation.needing_exception}:
        raise UnderwritingError("no_exception_needed", "That rule does not need an exception.")
    row = PolicyException(
        case_id=case.id,
        rule_id=rule_id,
        reason=check_wording(reason),
        compensating_factors=check_wording(compensating_factors),
        expires_on=expires_on,
        raised_by=_actor(user),
    )
    session.add(row)
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        "exception.raised",
        "policy_exception",
        row.id,
        {"rule_id": rule_id},
        row.reason,
    )
    return row


async def review_exception(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    exception_id: uuid.UUID,
    *,
    returned: bool,
    reason: str | None,
) -> PolicyException:
    require_unlocked(case)
    row = await session.get(PolicyException, exception_id)
    if row is None or row.case_id != case.id:
        raise UnderwritingError("not_found", "Exception not found", 404)
    if row.status != ExceptionStatus.RAISED:
        raise UnderwritingError("already_reviewed", "This exception was already looked at.")
    if row.raised_by == _actor(user):
        raise UnderwritingError(
            "second_person_needed", "A different person must review this exception."
        )
    if returned:
        row.return_reason = check_wording(reason or "")
    row.status = ExceptionStatus.RETURNED if returned else ExceptionStatus.REVIEWED
    row.reviewed_by, row.reviewed_at = _actor(user), datetime.now(UTC)
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        f"exception.{row.status.value}",
        "policy_exception",
        row.id,
        {"rule_id": row.rule_id},
        row.return_reason,
    )
    return row


async def exceptions_of(session: AsyncSession, case_id: uuid.UUID) -> list[PolicyException]:
    rows = await session.scalars(
        sa.select(PolicyException)
        .where(PolicyException.case_id == case_id)
        .order_by(PolicyException.created_at)
    )
    return list(rows)


async def _unreviewed_rules(
    session: AsyncSession, case_id: uuid.UUID, evaluation: Evaluation
) -> list[str]:
    today = datetime.now(UTC).date()
    reviewed = {
        e.rule_id
        for e in await exceptions_of(session, case_id)
        if e.status == ExceptionStatus.REVIEWED and (e.expires_on is None or e.expires_on >= today)
    }
    return [r.rule_id for r in evaluation.needing_exception if r.rule_id not in reviewed]


# --- what must be looked at before Proceed ----------------------------------------------------


@dataclass(frozen=True)
class Point:
    """A mismatch or a "for review" result: someone notes that they looked at it."""

    key: str
    title: str
    subject: str  # what it says now
    mark: str  # the wording and value; a note about earlier ones does not count
    note: FileNote | None


def points_of(assessment: Assessment, notes: dict[tuple[str, str], FileNote]) -> list[Point]:
    found: list[tuple[str, str, str, str | None]] = [
        (
            f"compare:{c['key']}",
            f"{c['label']}: does not match",
            f"declared {c['declared']}, documented {c['documented']}",
            None,
        )
        for c in assessment.facts.comparisons
        if c["status"] == "differs"
    ]
    found += [
        (
            f"rule:{r.rule_id}",
            r.detail if r.title == "Enhanced review" else r.title,
            r.detail,
            r.value,
        )
        for r in assessment.evaluation.results
        if r.status == REVIEW
    ]
    points = []
    for key, title, subject, value in found:
        mark = subject if value is None else f"{subject} [{value}]"
        note = notes.get((FileNoteKind.LOOKED_AT.value, key))
        current = note is not None and note.subject == mark
        points.append(Point(key, title.rstrip("."), subject, mark, note if current else None))
    return points


async def _note(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    kind: FileNoteKind,
    key: str,
    subject: str,
    note: str,
    **amounts: Any,
) -> FileNote:
    row = FileNote(
        case_id=case.id,
        kind=kind,
        item_key=key,
        subject=subject,
        note=check_wording(note),
        recorded_by=_actor(user),
        currency_code="BBD",
        **amounts,
    )
    session.add(row)
    await session.flush()
    await _log(
        session, user, case.id, f"note.{kind.value}", "file_note", row.id, {"item": key}, row.note
    )
    return row


async def look_at(
    session: AsyncSession, user: CurrentUser, case: Case, key: str, note: str
) -> FileNote:
    require_unlocked(case)
    assessment = await refresh(session, case)
    point = next((p for p in points_of(assessment, {}) if p.key == key), None)
    if point is None:
        raise UnderwritingError("not_found", "There is nothing like that to look at.", 404)
    return await _note(session, user, case, FileNoteKind.LOOKED_AT, key, point.mark, note)


async def _conditions(session: AsyncSession, report: Report) -> list[ReviewCondition]:
    rows = await session.scalars(
        sa.select(ReviewCondition)
        .where(ReviewCondition.report_id == report.id)
        .order_by(ReviewCondition.position)
    )
    return list(rows)


def met_key(condition: ReviewCondition) -> str:
    """A mark that a condition is met belongs to its wording: edit it and it is open again,
    carry it to the next memo unchanged and it stays met."""
    words = condition.edited_text or condition.text
    return f"condition:{hashlib.sha256(words.encode()).hexdigest()}"


# A condition that asks for one of the checks a person records is met only once that check is on
# the file, whatever note is written against it.
_CHECK_WORDS: dict[CheckKind, tuple[str, re.Pattern[str]]] = {
    kind: (name, re.compile(pattern, re.IGNORECASE))
    for kind, name, pattern in (
        (CheckKind.EMPLOYER, "employer", r"\b(employer|employment) (check|verification)\b"),
        (CheckKind.SANCTIONS_AML, "sanctions and AML", r"\bsanctions\b|\bAML\b|anti-money"),
        (
            CheckKind.EXISTING_EXPOSURE,
            "existing borrowing",
            r"\bexisting (exposure|borrowing)( with the bank)? check\b"
            r"|\brecord\b.*\bexisting (exposure|borrowing)\b",
        ),
        (CheckKind.OTHER_INCOME, "other income", r"\bother income check\b"),
    )
}


def checks_named(words: str) -> frozenset[CheckKind]:
    """The recorded checks a condition's wording asks for."""
    return frozenset(kind for kind, (_, pattern) in _CHECK_WORDS.items() if pattern.search(words))


# What a consolidation condition is about, however it is worded.
_CONSOLIDATION_TOPICS: dict[str, re.Pattern[str]] = {
    topic: re.compile(pattern, re.IGNORECASE)
    for topic, pattern in (
        ("settlement", r"\b(settle\w*|paid)\b.*\bdirectly\b|\bdirectly\b.*\b(creditors?|lender)\b"),
        ("revolving", r"\brevolving\b"),
        (
            "increase",
            r"\b(increase|rise)\b[\w ]{0,30}\bdebt\b|\bdebt\b[\w ]{0,10}\b(increase|rise|goes up)",
        ),
    )
}

# The conditions code writes, in the same words on every run so none is listed twice.
SETTLE_CONDITION = "Confirm that the debts this loan pays off are paid directly to the creditors."
REVOLVING_CONDITION = (
    "Confirm that revolving limits on the cards or overdrafts paid off are closed or reduced."
)
_INCREASE_START = "Explain the increase in total debt of BBD "


def increase_condition(amount: str) -> str:
    return f"{_INCREASE_START}{amount} and how it is affordable."


def topics_of(words: str) -> frozenset[str]:
    return frozenset(t for t, pattern in _CONSOLIDATION_TOPICS.items() if pattern.search(words))


def is_outdated_increase(words: str, current: set[str]) -> bool:
    """Code's own question about an amount the debt no longer goes up by."""
    return words.startswith(_INCREASE_START) and words not in current


async def recorded_checks(session: AsyncSession, case_id: uuid.UUID) -> frozenset[CheckKind]:
    rows = await session.scalars(
        sa.select(VerificationCheck.kind).where(VerificationCheck.case_id == case_id)
    )
    return frozenset(rows)


def met_note(
    condition: ReviewCondition,
    notes: dict[tuple[str, str], FileNote],
    recorded: frozenset[CheckKind],
) -> FileNote | None:
    """The note that marks a condition met, if it counts."""
    if checks_named(condition.edited_text or condition.text) - recorded:
        return None
    return notes.get((FileNoteKind.CONDITION_MET.value, met_key(condition)))


async def mark_condition_met(
    session: AsyncSession, user: CurrentUser, case: Case, condition_id: uuid.UUID, note: str
) -> FileNote:
    require_unlocked(case)
    report = await latest_report(session, case)
    condition = await session.get(ReviewCondition, condition_id)
    if report is None or condition is None or condition.report_id != report.id:
        raise UnderwritingError("not_found", "Condition not found on the current memo.", 404)
    if condition.decision not in (ConditionDecision.ACCEPTED, ConditionDecision.EDITED):
        raise UnderwritingError("not_accepted", "Only an accepted condition can be met.")
    asked = checks_named(condition.edited_text or condition.text)
    missing = asked - await recorded_checks(session, case.id)
    if missing:
        names = ", ".join(name for kind, (name, _) in _CHECK_WORDS.items() if kind in missing)
        raise UnderwritingError(
            "check_not_recorded",
            f"Record the {names} check under Checks and exceptions first. "
            "This condition is met only once the check is on the file.",
        )
    return await _note(
        session,
        user,
        case,
        FileNoteKind.CONDITION_MET,
        met_key(condition),
        condition.edited_text or condition.text,
        note,
    )


async def mark_paid_off(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    key: str,
    paid_off: bool,
    note: str,
) -> FileNote:
    """Say that this loan pays off an existing debt (or no longer does). The sums then rerun."""
    require_unlocked(case)
    application = await _application(session, case.id)
    if application.purpose != "debt_consolidation":
        raise UnderwritingError("not_consolidation", "This loan is not for paying off debts.")
    facts = await pl_inputs.gather(session, case)
    debt = next((d for d in facts.debts if d["key"] == key), None)
    if debt is None:
        raise UnderwritingError("not_found", "That debt is not on the file.", 404)
    if paid_off:
        marked = sum((d["balance"] for d in facts.debts if d["paid_off"] and d["key"] != key), ZERO)
        amount = facts.inputs.amount or ZERO
        if marked + debt["balance"] > amount:
            raise UnderwritingError(
                "more_than_loan", "The debts marked would add up to more than the loan.", 422
            )
    row = await _note(
        session,
        user,
        case,
        FileNoteKind.PAID_OFF,
        key,
        debt["label"],
        note,
        applies=paid_off,
        monthly_payment=debt["monthly_payment"],
        balance=debt["balance"],
    )
    await refresh(session, case)
    return row


async def correct_answers(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    changes: dict[str, Any],
    reason: str,
) -> int:
    """Staff correct what the borrower typed. A new version is added with who and why; the
    borrower's own version is kept. The amount and term asked for are never changed here."""
    require_unlocked(case)
    if case.status == CaseStatus.DRAFT:
        raise UnderwritingError("still_draft", "The borrower is still filling this in.")
    why = check_wording(reason)
    version, previous = await pl_inputs.latest_answers(session, case.id)
    changed = {k: v for k, v in changes.items() if previous.get(k) != v}
    if not changed:
        raise UnderwritingError("nothing_changed", "Nothing is different.", 422)
    row = ApplicationVersion(
        case_id=case.id,
        version=version + 1,
        answers={**previous, **changed},
        created_by=_actor(user),
        reason=why,
    )
    session.add(row)
    if "full_name" in changed:
        case.borrower_names = [str(changed["full_name"])[:200]]
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        "application.corrected",
        "application_version",
        row.id,
        {"fields": sorted(changed), "version": version + 1},
        why,
    )
    await refresh(session, case)
    return version + 1


# --- revised terms that nobody answered -------------------------------------------------------


def terms_expire_on(sent: LoanTermProposal) -> date | None:
    """The last day revised terms can be answered, if the policy sets one (BB-22)."""
    days = get_pack().value("revised_terms_days", datetime.now(UTC).date())
    return None if days is None else (sent.created_at + timedelta(days=int(days))).date()


async def expire_terms(session: AsyncSession, case: Case) -> None:
    """Close revised terms that ran out. Called wherever they are about to be shown or used."""
    sent = await session.scalar(
        sa.select(LoanTermProposal).where(
            LoanTermProposal.case_id == case.id, LoanTermProposal.status == ProposalStatus.SENT
        )
    )
    if sent is None:
        return
    last = terms_expire_on(sent)
    if last is None or datetime.now(UTC).date() <= last:
        return
    sent.status = ProposalStatus.EXPIRED
    sent.responded_at = datetime.now(UTC)
    if case.status == CaseStatus.WAITING_FOR_RESPONSE:
        await case_status.move(
            session,
            case,
            CaseStatus.WITH_OUR_TEAM,
            actor_id=None,
            role="system",
            reason="revised terms expired",
        )
    await session.flush()


# --- talking to the borrower ----------------------------------------------------------------


async def _open_request(session: AsyncSession, case_id: uuid.UUID) -> InformationRequest | None:
    return await session.scalar(
        sa.select(InformationRequest).where(
            InformationRequest.case_id == case_id,
            InformationRequest.status == RequestStatus.OPEN,
        )
    )


async def request_information(
    session: AsyncSession, user: CurrentUser, case: Case, message: str
) -> InformationRequest:
    require_unlocked(case)
    text = check_wording(message)
    if await _open_request(session, case.id) is not None:
        raise UnderwritingError("request_open", "A request is already open.")
    row = InformationRequest(case_id=case.id, message=text, created_by=_actor(user))
    session.add(row)
    await session.flush()
    await _move(session, user, case, CaseStatus.MORE_INFORMATION_NEEDED, "information requested")
    await _log(session, user, case.id, "information.requested", "information_request", row.id)
    return row


async def cancel_request(session: AsyncSession, user: CurrentUser, case: Case) -> None:
    require_unlocked(case)
    row = await _open_request(session, case.id)
    if row is None:
        raise UnderwritingError("no_request", "There is no open request.")
    row.status = RequestStatus.CANCELLED
    row.closed_by, row.closed_at = _actor(user), datetime.now(UTC)
    await _move(session, user, case, CaseStatus.WITH_OUR_TEAM, "request cancelled")
    await _log(session, user, case.id, "information.cancelled", "information_request", row.id)


async def release_message(
    session: AsyncSession, user: CurrentUser, case: Case, body: str
) -> BorrowerMessage:
    row = BorrowerMessage(case_id=case.id, body=check_wording(body), released_by=_actor(user))
    session.add(row)
    await session.flush()
    await _log(session, user, case.id, "message.released", "borrower_message", row.id)
    return row


async def _move(
    session: AsyncSession, user: CurrentUser, case: Case, to: CaseStatus, reason: str | None
) -> None:
    try:
        await case_status.move(
            session, case, to, actor_id=_actor(user), role=user.role.value, reason=reason
        )
    except case_status.StatusError as exc:
        raise UnderwritingError("wrong_status", str(exc)) from None


# --- revised terms --------------------------------------------------------------------------


async def simulate(
    session: AsyncSession, user: CurrentUser, case: Case, amount: Decimal, term_months: int
) -> Assessment:
    """The same checks on other terms. Stored as a what-if; the requested terms never change."""
    require_unlocked(case)
    application = await _application(session, case.id)
    if amount <= 0 or term_months <= 0:
        raise UnderwritingError("invalid_terms", "Enter a positive amount and term.", 422)
    if application.amount is not None and amount > application.amount:
        raise UnderwritingError(
            "above_request", "Revised terms cannot be for more than was asked for.", 422
        )
    facts = await pl_inputs.gather(session, case)
    inputs = replace(facts.inputs, amount=amount, term_months=term_months)
    result = evaluate(get_pack(), inputs)
    row = _row(case.id, EvaluationMode.WHAT_IF, inputs, result, facts.sources, _actor(user))
    session.add(row)
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        "terms.simulated",
        "policy_evaluation",
        row.id,
        {"amount": str(amount), "term_months": term_months},
    )
    return Assessment(row, facts, result)


async def send_blockers(session: AsyncSession, case: Case, evaluation: Evaluation) -> list[str]:
    """Why these revised terms may not be sent. Mandatory rules cannot be passed by."""
    blockers: list[str] = []
    if evaluation.pending_checks:
        blockers.append("Record every employer, screening and exposure check first.")
    if evaluation.prohibited:
        blockers.append("A prohibited rule is hit.")
    if any(r.status == CANNOT_CHECK for r in evaluation.results):
        blockers.append("Some rules cannot be checked.")
    if any(r.rule_id == "R-RESIDUAL" and r.status != WITHIN for r in evaluation.results):
        blockers.append("The money left each month is below the minimum.")
    if await _unreviewed_rules(session, case.id, evaluation):
        blockers.append("An exception still needs a second person's review.")
    if evaluation.second_review_reasons and not await _has_second_review(session, case):
        blockers.append("Above Credit Officer authority: a second person must sign off first.")
    return blockers


async def proposals_of(session: AsyncSession, case_id: uuid.UUID) -> list[LoanTermProposal]:
    rows = await session.scalars(
        sa.select(LoanTermProposal)
        .where(LoanTermProposal.case_id == case_id)
        .order_by(LoanTermProposal.created_at)
    )
    return list(rows)


async def send_terms(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    amount: Decimal,
    term_months: int,
) -> LoanTermProposal:
    require_unlocked(case)
    if case.status != CaseStatus.WITH_OUR_TEAM:
        raise UnderwritingError("wrong_status", "Cancel the open request or revised terms first.")
    assessment = await simulate(session, user, case, amount, term_months)
    result = assessment.evaluation
    blockers = await send_blockers(session, case, result)
    if blockers:
        raise UnderwritingError("terms_blocked", " ".join(blockers))
    assert result.annual_rate is not None and result.instalment is not None
    assert result.total_repayable is not None
    row = LoanTermProposal(
        case_id=case.id,
        amount=amount,
        term_months=term_months,
        annual_rate=result.annual_rate,
        instalment=result.instalment,
        total_repayable=result.total_repayable,
        currency_code="BBD",
        evaluation_id=assessment.row.id,
        sent_by=_actor(user),
    )
    session.add(row)
    await session.flush()
    await _move(session, user, case, CaseStatus.WAITING_FOR_RESPONSE, "revised terms sent")
    await _log(
        session,
        user,
        case.id,
        "terms.sent",
        "loan_term_proposal",
        row.id,
        {"amount": str(amount), "term_months": term_months},
    )
    return row


async def withdraw_terms(session: AsyncSession, user: CurrentUser, case: Case) -> None:
    require_unlocked(case)
    row = next(
        (p for p in await proposals_of(session, case.id) if p.status == ProposalStatus.SENT), None
    )
    if row is None:
        raise UnderwritingError("no_terms", "There are no revised terms waiting.")
    row.status = ProposalStatus.WITHDRAWN
    row.responded_at = datetime.now(UTC)
    await _move(session, user, case, CaseStatus.WITH_OUR_TEAM, "revised terms withdrawn")
    await _log(session, user, case.id, "terms.withdrawn", "loan_term_proposal", row.id)


# --- sign-off and outcome -------------------------------------------------------------------


def report_kind(case: Case) -> ReportKind:
    return (
        ReportKind.CREDIT_MEMO if case.product == Product.PERSONAL_LOAN else ReportKind.UNDERWRITING
    )


async def latest_report(session: AsyncSession, case: Case) -> Report | None:
    return await session.scalar(
        sa.select(Report)
        .where(Report.case_id == case.id, Report.kind == report_kind(case))
        .order_by(Report.created_at.desc(), Report.version.desc())
        .limit(1)
    )


async def sign_offs_of(session: AsyncSession, report: Report) -> list[SignOff]:
    rows = await session.scalars(
        sa.select(SignOff)
        .where(SignOff.report_id == report.id, SignOff.report_version == report.version)
        .order_by(SignOff.signed_at, SignOff.id)
    )
    return list(rows)


async def _has_second_review(session: AsyncSession, case: Case) -> bool:
    """A second person reviewed the memo of the file as it is now. A review of an earlier
    memo does not carry over."""
    report = await latest_report(session, case)
    if report is None or not await memo_is_current(session, case, report):
        return False
    return any(
        s.stage == SignOffStage.SECOND and s.outcome == SignOffOutcome.REVIEWED
        for s in await sign_offs_of(session, report)
    )


async def memo_is_current(session: AsyncSession, case: Case, report: Report) -> bool:
    """A memo describes one run of the checks. A later change needs a new memo."""
    if case.product != Product.PERSONAL_LOAN:
        return True
    latest = await latest_evaluation(session, case.id)
    return latest is not None and report.sections.get("evaluation_id") == str(latest.id)


async def sign_off_memo(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    *,
    returned: bool = False,
    note: str | None = None,
) -> SignOff:
    """Record that a person reviewed the memo. The second person's record is separate. Neither
    is a decision."""
    require_unlocked(case)
    assessment = await refresh(session, case)
    report = await latest_report(session, case)
    if report is None:
        raise UnderwritingError("no_memo", "Draft the credit memo first.")
    if not await memo_is_current(session, case, report):
        raise UnderwritingError(
            "memo_out_of_date", "The file changed after this memo. Draft it again."
        )
    records = await sign_offs_of(session, report)
    if any(s.signed_by == _actor(user) for s in records):
        raise UnderwritingError("already_signed", "You have already recorded your review.")
    stage = SignOffStage.SECOND if records else SignOffStage.FIRST
    if not returned and any(
        c.decision == ConditionDecision.PENDING for c in await _conditions(session, report)
    ):
        raise UnderwritingError(
            "conditions_pending", "Accept or reject every suggested condition first."
        )
    if returned and stage != SignOffStage.SECOND:
        raise UnderwritingError("nothing_to_return", "Only the second person can return it.")
    row = SignOff(
        report_id=report.id,
        case_id=case.id,
        report_version=report.version,
        signed_by=_actor(user),
        role=user.role.value,
        signed_at=datetime.now(UTC),
        note=check_wording(note or "") if returned else ((note or "").strip() or None),
        stage=stage,
        outcome=SignOffOutcome.RETURNED if returned else SignOffOutcome.REVIEWED,
    )
    session.add(row)
    needs_second = bool(assessment.evaluation.second_review_reasons)
    report.status = (
        ReportStatus.SIGNED_OFF
        if not returned and (stage == SignOffStage.SECOND or not needs_second)
        else ReportStatus.IN_REVIEW
    )
    await session.flush()
    await _log(
        session,
        user,
        case.id,
        "report.returned" if returned else "report.signed_off",
        "report",
        report.id,
        {"stage": stage.value, "version": report.version},
        row.note,
    )
    return row


async def _application(session: AsyncSession, case_id: uuid.UUID) -> Application:
    row = await session.scalar(sa.select(Application).where(Application.case_id == case_id))
    if row is None:
        raise UnderwritingError("no_application", "This case has no application.", 404)
    return row


async def outcomes_of(session: AsyncSession, case_id: uuid.UUID) -> list[ApplicationOutcome]:
    rows = await session.scalars(
        sa.select(ApplicationOutcome)
        .where(ApplicationOutcome.case_id == case_id)
        .order_by(ApplicationOutcome.created_at)
    )
    return list(rows)


async def outcome_blockers(
    session: AsyncSession, user: CurrentUser, case: Case, outcome: Outcome
) -> list[str]:
    """Everything that stops this person recording this outcome now."""
    blockers: list[str] = []
    await expire_terms(session, case)
    if case.status not in (CaseStatus.WITH_OUR_TEAM, CaseStatus.OPEN):
        blockers.append("Cancel the open request or revised terms first.")
    assessment = await refresh(session, case) if case.product == Product.PERSONAL_LOAN else None
    report = await latest_report(session, case)
    if report is None or report.status != ReportStatus.SIGNED_OFF:
        blockers.append("Sign off the current memo or report first.")
    elif not await memo_is_current(session, case, report):
        blockers.append("The file changed after the memo. Draft and sign it off again.")
    history = await outcomes_of(session, case.id)
    if history and history[-1].outcome == Outcome.REFER and history[-1].recorded_by == _actor(user):
        blockers.append("A referred file needs a different person.")
    if assessment is not None and outcome == Outcome.PROCEED:
        result = assessment.evaluation
        if result.prohibited:
            blockers.append("A prohibited rule is hit. No exception can override it.")
        if any(r.status == CANNOT_CHECK for r in result.results):
            blockers.append("Some rules cannot be checked.")
        if result.pending_checks:
            blockers.append("Record every employer, screening and exposure check.")
        if await _unreviewed_rules(session, case.id, result):
            blockers.append("An exception still needs a second person's review.")
        notes = await pl_inputs.notes_of(session, case.id)
        unseen = [p.title for p in points_of(assessment, notes) if p.note is None]
        if unseen:
            blockers.append(f"Note that you have looked at: {'; '.join(unseen)}.")
        if report is not None:
            conditions = await _conditions(session, report)
            if any(c.decision == ConditionDecision.PENDING for c in conditions):
                blockers.append("Accept or reject every suggested condition.")
            recorded = await recorded_checks(session, case.id)
            if any(
                c.decision in (ConditionDecision.ACCEPTED, ConditionDecision.EDITED)
                and met_note(c, notes, recorded) is None
                for c in conditions
            ):
                blockers.append("Mark each accepted condition as met.")
        _, _, accepted = await pl_inputs.current_terms(
            session, case.id, await _application(session, case.id)
        )
        if accepted is not None and accepted.inputs_changed:
            blockers.append("The file changed after the revised terms were accepted.")
    return blockers


async def record_outcome(
    session: AsyncSession, user: CurrentUser, case: Case, outcome: Outcome, reasons: str
) -> ApplicationOutcome:
    require_unlocked(case)
    text = check_wording(reasons)
    blockers = await outcome_blockers(session, user, case, outcome)
    if blockers:
        raise UnderwritingError("outcome_blocked", " ".join(blockers))
    report = await latest_report(session, case)
    assert report is not None
    evaluation = await latest_evaluation(session, case.id)
    row = ApplicationOutcome(
        case_id=case.id,
        outcome=outcome,
        reasons=text,
        report_id=report.id,
        evaluation_id=evaluation.id if evaluation else None,
        currency_code="BBD" if case.market == Market.BARBADOS else "USD",
        recorded_by=_actor(user),
    )
    if case.product == Product.PERSONAL_LOAN:
        application = await _application(session, case.id)
        amount, term, accepted = await pl_inputs.current_terms(session, case.id, application)
        row.amount, row.term_months = amount, term
        row.proposal_id = accepted.id if accepted else None
        if evaluation is not None:
            rate = next(
                (f["value"] for f in evaluation.figures if f["name"] == "annual_rate"), None
            )
            row.annual_rate = Decimal(rate) if rate else None
    session.add(row)
    await session.flush()
    # Refer passes the file on: the status does not change, and nothing is locked.
    if outcome != Outcome.REFER:
        await _move(session, user, case, CaseStatus.OUTCOME_RECORDED, outcome.value)
    await _log(
        session,
        user,
        case.id,
        "outcome.recorded",
        "application_outcome",
        row.id,
        {"outcome": outcome.value},
        text,
    )
    return row


async def reopen(session: AsyncSession, user: CurrentUser, case: Case, reason: str) -> None:
    if case.status != CaseStatus.OUTCOME_RECORDED:
        raise UnderwritingError("not_locked", "This file is not locked.")
    back = CaseStatus.OPEN if case.source == "staff" else CaseStatus.WITH_OUR_TEAM
    await _move(session, user, case, back, check_wording(reason))
    await _log(session, user, case.id, "outcome.reopened", "case", case.id, reason=reason)
