"""The underwriting copilot (Feature Design 6): findings in code, then Researcher, Writer, Critic.

    report = await run_underwriting(session, case_id)                       # a new run
    report = await run_underwriting(session, case_id, rerun=AgentName.CRITIC)  # one agent again

The report is written through ``report_writer`` as a draft; the underwriter reviews it. The
snapshot and the findings come from stored results; the agents write the narrative only. This
file builds what the graph needs (``graph.py``) and runs it.
"""

from __future__ import annotations

import uuid
from functools import partial
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.classic import research as classic_research
from app.agents.common.dossier import UNDERWRITING_FEATURES, build_dossier
from app.agents.common.research import research_record
from app.agents.common.runner import run_report
from app.agents.common.state import (
    AgentResult,
    ProgressFn,
    ReportContext,
    ReportState,
    initial_state,
)
from app.agents.common.writer import classic_critic_work
from app.agents.config import AgentsConfig, get_agents_config
from app.agents.scores import report_scores
from app.agents.underwriting.case import findings_of, questions, sections, spec_for
from app.agents.underwriting.critic import critic_work
from app.agents.underwriting.graph import build_graph
from app.db.enums import (
    AgentName,
    AgentRunStatus,
    AnalysisFeature,
    AnalysisStatus,
    ReportKind,
    ReviewPriority,
)
from app.db.models import AgentRun, AnalysisRun, Report
from app.llm import tracing
from app.llm.gateway import Gateway
from app.rag.store import RagStore, get_rag_store
from app.services import report_writer
from app.services.report_writer import ConditionDraft, ReportDraft


async def _previous_outputs(session: AsyncSession, run: AnalysisRun) -> dict[str, dict[str, Any]]:
    """The newest successful output of each agent in this run."""
    rows = (
        await session.execute(
            sa.select(AgentRun)
            .where(AgentRun.run_id == run.id, AgentRun.status == AgentRunStatus.SUCCEEDED)
            .order_by(AgentRun.attempt)
        )
    ).scalars()
    return {row.agent.value: row.output or {} for row in rows}


async def latest_underwriting_run(session: AsyncSession, case_id: uuid.UUID) -> AnalysisRun | None:
    return await session.scalar(
        sa.select(AnalysisRun)
        .where(AnalysisRun.case_id == case_id, AnalysisRun.feature == AnalysisFeature.UNDERWRITING)
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )


async def run_underwriting(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    run: AnalysisRun | None = None,
    rerun: AgentName | None = None,
    resume: bool = False,
    config: AgentsConfig | None = None,
    store: RagStore | None = None,
    gateway: Gateway | None = None,
    progress: ProgressFn | None = None,
    inputs: dict[str, Any] | None = None,
) -> Report:
    """Run the graph (or one agent of it again, or a stopped run carried on) and write the next
    report version.

    ``resume`` carries a run on from its last checkpoint (give the run, or the case's newest is
    used) without repeating the steps that finished. ``progress(stage, fraction)`` is told as each
    step starts. ``inputs`` is what ``ensure_inputs`` did (the analyses it ran), kept in the
    report's guardrail results. ``gateway`` is only for the fixed-questions Researcher (the
    guideline assistant, which is not an agent); the agents get their models from
    ``app.llm.models``. Flushes; the caller commits.
    """
    config = config or get_agents_config()
    previous: dict[str, dict[str, Any]] = {}
    if resume or rerun is not None:
        run = run or await latest_underwriting_run(session, case_id)
        if run is None:
            raise LookupError("no underwriting run to " + ("resume" if resume else "re-run"))
        if rerun is not None and not resume:
            previous = await _previous_outputs(session, run)
        run.status = AnalysisStatus.RUNNING
    elif run is None:
        run = await report_writer.start_run(
            session,
            case_id,
            AnalysisFeature.UNDERWRITING,
            created_by=user_id,
            config_versions={"agents": {"version": config.version, "label": config.label}},
        )
    active_run = run
    dossier = await build_dossier(
        session, case_id, UNDERWRITING_FEATURES, skip_codes=config.skip_codes
    )
    findings = findings_of(dossier, config)
    store = store or get_rag_store()

    async def fixed_questions() -> AgentResult:
        return await classic_research(
            questions(findings, config),
            store=store,
            gateway=gateway,
            concurrency=config.researcher_concurrency,
        )

    async def finalize(state: ReportState) -> uuid.UUID:
        draft = state["draft"]
        conditions = [
            ConditionDraft(text=c["text"], priority=ReviewPriority(c["priority"]))
            for c in (draft or {}).get("conditions", [])
        ]
        report = await report_writer.write_report(
            session,
            active_run,
            ReportKind.UNDERWRITING,
            ReportDraft(
                sections=sections(dossier, findings, draft, state["research"]),
                findings=[f.draft for f in findings],
                conditions=conditions,
                guardrail_results={
                    **state["guardrails"],
                    "agents_failed": state["failed"],
                    **research_record(state["research"]),
                    **({"inputs": inputs} if inputs is not None else {}),
                },
            ),
        )
        await report_writer.finish_run(session, active_run, AnalysisStatus.SUCCEEDED)
        return report.id

    ctx = ReportContext(
        session=session,
        run=active_run,
        config=config,
        store=store,
        make_spec=partial(spec_for, dossier, findings),
        finalize=finalize,
        critic=critic_work if config.graph.agentic_underwriting else classic_critic_work,
        dossier=dossier,
        progress=progress,
    )
    with tracing.work_span("work.underwriting_report", metadata={"case_id": str(case_id)}) as work:
        final = await run_report(
            partial(build_graph, classic=fixed_questions),
            ctx,
            None if resume else initial_state(rerun, previous),
            resume=resume,
        )
        report = await session.get(Report, uuid.UUID(str(final["report_id"])))
        assert report is not None  # finalize wrote it
        work.score(report_scores(report.guardrail_results))
    return report
