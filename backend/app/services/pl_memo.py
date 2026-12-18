"""The credit memo as it is stored, and what a person does with its suggested conditions.

Figures, rule results and findings come from code; the narrative, the policy references, the
what-if scenarios and the suggested conditions come from the underwriting copilot
(``app.agents.personal_banking``), checked in code. A suggested condition keeps the agents' words
beside a person's edit (rule 6).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    ConditionDecision,
    ConditionSource,
    ReportKind,
    ReportSource,
    ReportStatus,
    ReviewPriority,
)
from app.db.models import AnalysisRun, Case, Finding, Report, ReviewCondition
from app.services import audit, pl_underwriting
from app.services.credit_policy import get_pack
from app.services.personal_loan import CANNOT_CHECK, EXCEPTION, OUTSIDE, PROHIBITED, REVIEW
from app.services.pl_underwriting import Assessment, UnderwritingError
from app.services.report_writer import ConditionDraft, FindingDraft
from app.services.security import CurrentUser

PRIORITY = {
    PROHIBITED: ReviewPriority.SIGNIFICANT,
    OUTSIDE: ReviewPriority.SIGNIFICANT,
    EXCEPTION: ReviewPriority.SIGNIFICANT,
    CANNOT_CHECK: ReviewPriority.ATTENTION,
    REVIEW: ReviewPriority.ATTENTION,
}
STATUS_WORDS = {
    "within": "within policy",
    "review": "for review",
    "exception": "needs an exception",
    "outside": "outside policy",
    "prohibited": "prohibited by policy",
    "cannot_check": "cannot check",
}


async def write_memo(
    session: AsyncSession,
    case: Case,
    run: AnalysisRun,
    assessment: Assessment,
    *,
    narrative: dict[str, Any] | None,
    findings: Sequence[FindingDraft],
    conditions: Sequence[ConditionDraft],
    research: dict[str, Any],
    guardrails: dict[str, Any],
) -> Report:
    """Store the next version of the case's memo. An earlier version is never changed."""
    previous = await session.scalar(
        sa.select(sa.func.max(Report.version)).where(
            Report.case_id == case.id, Report.kind == ReportKind.CREDIT_MEMO
        )
    )
    earlier = await session.scalar(
        sa.select(Report).where(
            Report.case_id == case.id,
            Report.kind == ReportKind.CREDIT_MEMO,
            Report.version == previous,
        )
    )
    carried = [
        c
        for c in (await conditions_of(session, earlier) if earlier else [])
        if c.decision in (ConditionDecision.ACCEPTED, ConditionDecision.EDITED)
    ]
    current = {c.text for c in conditions}
    carried = [
        c
        for c in carried
        if not pl_underwriting.is_outdated_increase(c.edited_text or c.text, current)
    ]
    pack = get_pack()
    result = assessment.evaluation
    inputs = assessment.facts.inputs
    exceptions = await pl_underwriting.exceptions_of(session, case.id)
    report = Report(
        run_id=run.id,
        case_id=case.id,
        kind=ReportKind.CREDIT_MEMO,
        version=(previous or 0) + 1,
        sections={
            "evaluation_id": str(assessment.row.id),
            "pack_version": pack.version,
            "label": "illustrative",
            "terms": {
                "amount": str(inputs.amount),
                "term_months": inputs.term_months,
                "purpose": inputs.purpose,
            },
            "lane": result.lane.value,
            "figures": [f.to_json() for f in result.figures],
            "rules": [r.to_json() for r in result.results],
            "comparisons": assessment.facts.comparisons,
            "checks": [{"kind": k, "result": v} for k, v in inputs.checks],
            "exceptions": [
                {"rule_id": e.rule_id, "status": e.status.value, "reason": e.reason}
                for e in exceptions
            ],
            "narrative": narrative,
            "policy_references": [
                {key: r[key] for key in ("passage_id", "source", "summary")}
                for r in research.get("references", [])
            ],
            "what_if_scenarios": research.get("what_if", []),
        },
        guardrail_results=guardrails,
        source=ReportSource.AGENTS,
        created_at=datetime.now(UTC),
    )
    session.add(report)
    await session.flush()
    for finding in findings:
        session.add(
            Finding(
                report_id=report.id,
                priority=finding.priority,
                title=finding.title,
                detail=finding.detail,
                evidence=list(finding.evidence),
            )
        )
    for position, kept in enumerate(carried, start=1):
        session.add(
            ReviewCondition(
                report_id=report.id,
                position=position,
                text=kept.text,
                priority=kept.priority,
                source=kept.source,
                decision=kept.decision,
                edited_text=kept.edited_text,
                reason=kept.reason,
                decided_by=kept.decided_by,
                decided_at=kept.decided_at,
            )
        )
    known = {words for c in carried for words in (c.text, c.edited_text)}
    # What an accepted condition already asks for is not asked for again in other words.
    asked: set[Any] = set()
    topics: set[str] = set()
    for kept in carried:
        words = kept.edited_text or kept.text
        asked |= pl_underwriting.checks_named(words)
        topics |= pl_underwriting.topics_of(words)
    fresh = []
    for condition in conditions:
        named = pl_underwriting.checks_named(condition.text)
        about = pl_underwriting.topics_of(condition.text)
        repeat = (condition.text.startswith("Record ") and named and named <= asked) or (
            about and about <= topics
        )
        if condition.text not in known and not repeat:
            fresh.append(condition)
    for position, condition in enumerate(fresh, start=len(carried) + 1):
        session.add(
            ReviewCondition(
                report_id=report.id,
                position=position,
                text=condition.text,
                priority=condition.priority,
                source=ConditionSource.AGENT,
            )
        )
    await session.flush()
    return report


async def conditions_of(session: AsyncSession, report: Report) -> list[ReviewCondition]:
    rows = await session.scalars(
        sa.select(ReviewCondition)
        .where(ReviewCondition.report_id == report.id)
        .order_by(ReviewCondition.position)
    )
    return list(rows)


async def _open_memo(session: AsyncSession, case: Case) -> Report:
    """The memo whose conditions may still change: the current one, before anyone signs it."""
    pl_underwriting.require_unlocked(case)
    report = await pl_underwriting.latest_report(session, case)
    if report is None:
        raise UnderwritingError("no_memo", "Run the underwriting copilot first.")
    if report.status != ReportStatus.DRAFT:
        raise UnderwritingError(
            "memo_signed", "This memo has a sign-off. Run the copilot again to change conditions."
        )
    return report


async def _record(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    action: str,
    condition: ReviewCondition,
    before: dict[str, Any] | None = None,
) -> None:
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action=action,
        entity_type="condition",
        entity_id=condition.id,
        case_id=case.id,
        before=before,
        after={
            "decision": condition.decision.value,
            "edited_text": condition.edited_text,
            "original_text": condition.text,
        },
        reason=condition.reason,
    )


async def decide_condition(
    session: AsyncSession,
    user: CurrentUser,
    case: Case,
    condition_id: uuid.UUID,
    *,
    decision: ConditionDecision,
    text: str | None,
    reason: str | None,
) -> None:
    """Accept, edit or reject a suggested condition. An edit needs the new text and a reason; a
    rejection needs a reason."""
    report = await _open_memo(session, case)
    condition = await session.get(ReviewCondition, condition_id)
    if condition is None or condition.report_id != report.id:
        raise UnderwritingError("not_found", "That condition is not on the current memo.", 404)
    if decision == ConditionDecision.PENDING:
        raise UnderwritingError("invalid_decision", "Choose accept, edit or reject.", 422)
    reason = (reason or "").strip() or None
    if decision != ConditionDecision.ACCEPTED and reason is None:
        raise UnderwritingError("invalid_decision", "Say why.", 422)
    edited = None
    if decision == ConditionDecision.EDITED:
        edited = pl_underwriting.check_wording(text or "")
    before = {"decision": condition.decision.value, "edited_text": condition.edited_text}
    condition.decision, condition.edited_text, condition.reason = decision, edited, reason
    condition.decided_by, condition.decided_at = uuid.UUID(user.id), datetime.now(UTC)
    await session.flush()
    await _record(session, user, case, f"memo.condition_{decision.value}", condition, before)


async def add_condition(session: AsyncSession, user: CurrentUser, case: Case, text: str) -> None:
    """A condition of the reviewer's own, recorded as theirs."""
    report = await _open_memo(session, case)
    cleaned = pl_underwriting.check_wording(text)
    existing = await conditions_of(session, report)
    condition = ReviewCondition(
        report_id=report.id,
        position=max((c.position for c in existing), default=0) + 1,
        text=cleaned,
        priority=ReviewPriority.ATTENTION,
        source=ConditionSource.USER,
        decision=ConditionDecision.ACCEPTED,
        decided_by=uuid.UUID(user.id),
        decided_at=datetime.now(UTC),
    )
    session.add(condition)
    await session.flush()
    await _record(session, user, case, "memo.condition_added", condition)
