"""Where a loss mitigation case stands, put together for the pipeline screen. Read only."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import AnalysisFeature, JobStatus, PipelineStage, ReportKind, ReportStatus
from app.db.models import AnalysisRun, Job, LoanRecord
from app.services import case_stages, reports, second_review, timing_runs
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.rules_config import LoadedRuleSet


@dataclass(frozen=True)
class PipelineView:
    run_id: uuid.UUID | None
    job: Job | None
    next_action: case_stages.NextAction
    rule_set: LoadedRuleSet | None
    stages: list[case_stages.StageState]


async def _rule_set(session: AsyncSession, case_id: uuid.UUID) -> LoadedRuleSet | None:
    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    return get_pipeline_config().rule_set_for(record.investor) if record else None


async def _signed_off(session: AsyncSession, case_id: uuid.UUID) -> bool:
    report = await reports.latest_report(session, case_id, ReportKind.LM_RECOMMENDATION)
    return (
        report is not None
        and report.status == ReportStatus.SIGNED_OFF
        and not await case_stages.report_is_out_of_date(session, report)
    )


async def load(
    session: AsyncSession, case_id: uuid.UUID, *, job: Job | None, active: bool
) -> PipelineView:
    """``job`` is the case's newest pipeline job; ``active`` says it is queued or running."""
    run_id = await session.scalar(
        sa.select(AnalysisRun.id)
        .where(AnalysisRun.case_id == case_id, AnalysisRun.feature == AnalysisFeature.LM_PIPELINE)
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    running = None
    if active and job is not None and job.status == JobStatus.RUNNING:
        running = next((s for s in PipelineStage if s.value == job.stage), None)
    states = await case_stages.load_states(session, case_id, running=running)
    return PipelineView(
        run_id=run_id,
        job=job,
        next_action=case_stages.next_action(
            states,
            job_active=active,
            report_signed_off=await _signed_off(session, case_id),
            timing_notes=timing_runs.notes(await timing_runs.load(session, case_id)),
            review_state=(await second_review.load(session, case_id)).state,
        ),
        rule_set=await _rule_set(session, case_id),
        stages=states,
    )
