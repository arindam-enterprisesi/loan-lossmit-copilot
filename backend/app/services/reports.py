"""Reading a case's newest report, with its findings, conditions, agent runs and sign-offs.

The agents (Arindam's graph, D7 and D8) write into these tables; the seeded samples in
``app/db/demo`` fill them until then. This module only reads: the review actions are in
``review_conditions``. A run is never edited into something else, so "latest" is the newest run's
newest report version.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import AgentRunName, ReportKind
from app.db.models import (
    AgentRun,
    AgentToolCall,
    AnalysisRun,
    Calculation,
    Finding,
    LenderView,
    Report,
    ReportAnnotation,
    ReviewCondition,
    SignOff,
    WaterfallResult,
)

if TYPE_CHECKING:
    from app.services.second_review import Review

# The order the run log is shown in within one attempt.
WORKFLOW_ORDER = (
    AgentRunName.SUPERVISOR,
    AgentRunName.GUIDELINE_RESEARCHER,
    AgentRunName.REGULATION_RESEARCHER,
    AgentRunName.WHATIF_ANALYST,
    AgentRunName.RESEARCHER,
    AgentRunName.WRITER,
    AgentRunName.CRITIC,
    AgentRunName.COMMUNICATIONS_DRAFTER,
)


@dataclass
class ReportView:
    run: AnalysisRun
    report: Report
    findings: list[Finding]
    conditions: list[ReviewCondition]
    agent_runs: list[AgentRun]
    sign_offs: list[SignOff]
    agent_tool_calls: list[AgentToolCall] = field(default_factory=list)


@dataclass
class WaterfallView:
    run: AnalysisRun
    options: list[WaterfallResult]
    lender_view: LenderView | None
    calculations: dict[uuid.UUID, Calculation]
    # The run's newest report, or else the newest one of an earlier run, marked out of date.
    report: ReportView | None
    report_out_of_date: bool = False
    # People's notes on the report shown, oldest first.
    annotations: list[ReportAnnotation] = field(default_factory=list)
    review: Review | None = None


async def latest_report(
    session: AsyncSession, case_id: uuid.UUID, kind: ReportKind
) -> Report | None:
    """The newest report of the kind: the newest run's highest version."""
    return await session.scalar(
        sa.select(Report)
        .join(AnalysisRun, AnalysisRun.id == Report.run_id)
        .where(Report.case_id == case_id, Report.kind == kind)
        .order_by(AnalysisRun.started_at.desc(), Report.version.desc(), Report.id)
        .limit(1)
    )


async def load_report_view(session: AsyncSession, report: Report) -> ReportView:
    run = await session.get(AnalysisRun, report.run_id)
    assert run is not None  # the foreign key guarantees it
    findings = (
        (
            await session.execute(
                sa.select(Finding)
                .where(Finding.report_id == report.id)
                .order_by(
                    sa.case(
                        (Finding.priority == "significant", 0),
                        (Finding.priority == "attention", 1),
                        else_=2,
                    ),
                    Finding.created_at,
                    Finding.id,
                )
            )
        )
        .scalars()
        .all()
    )
    conditions = (
        (
            await session.execute(
                sa.select(ReviewCondition)
                .where(ReviewCondition.report_id == report.id)
                .order_by(ReviewCondition.position, ReviewCondition.created_at, ReviewCondition.id)
            )
        )
        .scalars()
        .all()
    )
    agents = (
        (
            await session.execute(
                sa.select(AgentRun)
                .where(AgentRun.run_id == report.run_id)
                .order_by(
                    AgentRun.attempt,
                    # The workflow's order, not the alphabet's (rows made together share a time):
                    # the Supervisor plans, the sub-agents research, then the three agents run.
                    sa.case(
                        {name.value: rank for rank, name in enumerate(WORKFLOW_ORDER)},
                        value=AgentRun.agent,
                        else_=len(WORKFLOW_ORDER),
                    ),
                    AgentRun.created_at,
                )
            )
        )
        .scalars()
        .all()
    )
    tool_calls = (
        (
            await session.execute(
                sa.select(AgentToolCall)
                .where(AgentToolCall.run_id == report.run_id)
                .order_by(AgentToolCall.seq)
            )
        )
        .scalars()
        .all()
    )
    sign_offs = (
        (
            await session.execute(
                sa.select(SignOff)
                .where(SignOff.report_id == report.id)
                .order_by(SignOff.signed_at, SignOff.id)
            )
        )
        .scalars()
        .all()
    )
    return ReportView(
        run,
        report,
        list(findings),
        list(conditions),
        list(agents),
        list(sign_offs),
        list(tool_calls),
    )


async def latest_waterfall_run(session: AsyncSession, case_id: uuid.UUID) -> AnalysisRun | None:
    return await session.scalar(
        sa.select(AnalysisRun)
        .where(AnalysisRun.case_id == case_id, AnalysisRun.feature == "lm_recommendation")
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )


async def load_waterfall_view(session: AsyncSession, run: AnalysisRun) -> WaterfallView:
    options = (
        (
            await session.execute(
                sa.select(WaterfallResult)
                .where(WaterfallResult.run_id == run.id)
                .order_by(WaterfallResult.order_no)
            )
        )
        .scalars()
        .all()
    )
    lender = await session.scalar(sa.select(LenderView).where(LenderView.run_id == run.id))
    wanted = list(lender.calculation_ids) if lender else []
    calcs = {}
    if wanted:
        rows = (
            (await session.execute(sa.select(Calculation).where(Calculation.id.in_(wanted))))
            .scalars()
            .all()
        )
        calcs = {c.id: c for c in rows}
    from app.services import case_stages, second_review  # they read through this module

    report = await session.scalar(
        sa.select(Report).where(Report.run_id == run.id).order_by(Report.version.desc()).limit(1)
    ) or await latest_report(session, run.case_id, ReportKind.LM_RECOMMENDATION)
    return WaterfallView(
        run=run,
        options=list(options),
        lender_view=lender,
        calculations=calcs,
        report=await load_report_view(session, report) if report else None,
        report_out_of_date=bool(
            report and await case_stages.report_is_out_of_date(session, report)
        ),
        annotations=await _annotations(session, report) if report else [],
        review=await second_review.load(session, run.case_id),
    )


async def _annotations(session: AsyncSession, report: Report) -> list[ReportAnnotation]:
    rows = await session.execute(
        sa.select(ReportAnnotation)
        .where(ReportAnnotation.report_id == report.id)
        .order_by(ReportAnnotation.created_at, ReportAnnotation.id)
    )
    return list(rows.scalars())
