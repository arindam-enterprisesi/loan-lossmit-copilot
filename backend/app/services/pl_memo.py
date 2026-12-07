"""The credit memo: figures and findings from code, narrative from a Writer checked by a Critic
and then by code. Without a model the memo is still complete; its narrative says it is not
available.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    AnalysisFeature,
    AnalysisStatus,
    ReportKind,
    ReviewPriority,
)
from app.db.models import AnalysisRun, Case, Finding, Report
from app.llm.checks import check_figures, decision_words, numbers_in
from app.llm.gateway import get_gateway
from app.services import audit, pl_underwriting
from app.services.credit_policy import get_pack
from app.services.personal_loan import CANNOT_CHECK, EXCEPTION, OUTSIDE, PROHIBITED, REVIEW
from app.services.security import CurrentUser
from app.settings import get_settings

logger = logging.getLogger(__name__)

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


class MemoDraft(BaseModel):
    summary: str = Field(description="Three to five plain sentences.")
    strengths: list[str]
    points_to_review: list[str]
    questions: list[str]


class MemoReview(BaseModel):
    problems: list[str] = Field(description="Unsupported or decision-like sentences.")


def facts_text(assessment: pl_underwriting.Assessment, case: Case) -> str:
    lines = [f"[case] {case.case_ref}, personal loan, Barbados, BBD"]
    inputs = assessment.facts.inputs
    lines.append(
        f"[terms] amount {inputs.amount}, term {inputs.term_months} months, "
        f"purpose {inputs.purpose}"
    )
    for f in assessment.evaluation.figures:
        value = f"{f.value * 100:.2f}%" if f.unit == "ratio" else f"{f.value}"
        lines.append(f"[{f.name}] {value} ({f.working})")
    for r in assessment.evaluation.results:
        lines.append(f"[{r.rule_id}] {r.title}: {STATUS_WORDS[r.status]}. {r.detail}")
    for c in assessment.facts.comparisons:
        lines.append(
            f"[compare.{c['key']}] {c['label']}: declared {c['declared']}, "
            f"documented {c['documented']} ({c['status']})"
        )
    for kind, result in inputs.checks:
        lines.append(f"[check.{kind}] {result}")
    return "\n".join(lines)


def _code_problems(draft: MemoDraft, facts: str) -> list[str]:
    text = "\n".join([draft.summary, *draft.strengths, *draft.points_to_review, *draft.questions])
    problems = [f"decision wording: {w}" for w in decision_words(text)]
    problems += [f"a figure not in the facts: {n}" for n in check_figures(text, numbers_in(facts))]
    return problems


async def _narrative(facts: str) -> tuple[MemoDraft | None, dict[str, Any]]:
    """Writer, then Critic, with one redraft. A draft that still fails the code checks is
    dropped rather than shown."""
    if get_settings().pipeline_llm == "fake":
        return None, {"narrative": "models are switched off"}
    gateway = get_gateway()
    fixes = "none"
    draft: MemoDraft | None = None
    notes: list[str] = []
    try:
        for _ in range(2):
            written = await gateway.run(
                "pl_memo", "pl-memo@1", {"facts": facts, "fixes": fixes}, MemoDraft
            )
            draft = written.output
            review = await gateway.run(
                "pl_memo_critic",
                "pl-critic@1",
                {"facts": facts, "draft": draft.model_dump_json(indent=1)},
                MemoReview,
            )
            notes = _code_problems(draft, facts) + review.output.problems
            if not notes:
                break
            fixes = "\n".join(notes)
    except Exception as exc:  # a model failure must not stop the memo
        logger.warning("credit memo narrative failed: %s", type(exc).__name__)
        return None, {"narrative": "not available: the model call failed"}
    if draft is None or _code_problems(draft, facts):
        return None, {"narrative": "removed by the code checks", "problems": notes}
    return draft, {"narrative": "written", "critic_notes": notes}


async def draft_memo(session: AsyncSession, user: CurrentUser, case: Case) -> Report:
    pl_underwriting.require_unlocked(case)
    assessment = await pl_underwriting.refresh(session, case)
    facts = facts_text(assessment, case)
    narrative, guardrails = await _narrative(facts)
    pack = get_pack()
    now = datetime.now(UTC)
    run = AnalysisRun(
        case_id=case.id,
        feature=AnalysisFeature.PERSONAL_LOAN,
        status=AnalysisStatus.SUCCEEDED,
        config_versions={
            "credit_policy": {
                "name": "bb_personal_loan",
                "version": pack.version,
                "label": "illustrative",
                "hash": pack.content_hash,
            }
        },
        started_at=now,
        finished_at=now,
        created_by=uuid.UUID(user.id),
    )
    session.add(run)
    await session.flush()
    previous = await session.scalar(
        sa.select(sa.func.max(Report.version)).where(
            Report.case_id == case.id, Report.kind == ReportKind.CREDIT_MEMO
        )
    )
    result = assessment.evaluation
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
                "amount": str(assessment.facts.inputs.amount),
                "term_months": assessment.facts.inputs.term_months,
                "purpose": assessment.facts.inputs.purpose,
            },
            "lane": result.lane.value,
            "figures": [f.to_json() for f in result.figures],
            "rules": [r.to_json() for r in result.results],
            "comparisons": assessment.facts.comparisons,
            "checks": [{"kind": k, "result": v} for k, v in assessment.facts.inputs.checks],
            "exceptions": [
                {"rule_id": e.rule_id, "status": e.status.value, "reason": e.reason}
                for e in exceptions
            ],
            "narrative": narrative.model_dump() if narrative else None,
        },
        guardrail_results=guardrails,
        created_at=now,
    )
    session.add(report)
    await session.flush()
    for r in result.results:
        if r.status in PRIORITY:
            session.add(
                Finding(
                    report_id=report.id,
                    priority=PRIORITY[r.status],
                    title=f"{r.title}: {STATUS_WORDS[r.status]}",
                    detail=r.detail,
                    evidence=[
                        {"type": "rule", "id": r.rule_id, "clause": r.clause},
                        {"type": "calculation", "id": str(assessment.row.id)},
                    ],
                )
            )
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="report.drafted",
        entity_type="report",
        entity_id=report.id,
        case_id=case.id,
        after={"kind": "credit_memo", "version": report.version},
    )
    await session.flush()
    return report
