"""The underwriting copilot (Feature Design 6): findings in code, then Researcher, Writer, Critic.

    report = await run_underwriting(session, case_id)                       # a new run
    report = await run_underwriting(session, case_id, rerun=AgentName.CRITIC)  # one agent again

The report is written through ``report_writer`` as a draft; the underwriter reviews it. The
snapshot and the findings come from stored results; the agents write the narrative only.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.dossier import UNDERWRITING_FEATURES, Dossier, build_dossier
from app.agents.findings import CodedFinding, build_findings, render_findings
from app.agents.graph import AgentContext, AgenticSetup, GraphState, ProgressFn, run_graph
from app.agents.research import (
    GUIDELINE,
    WHATIF,
    default_plan,
    find_gaps,
    merge_research,
    research_record,
    working_notes,
)
from app.agents.subagents import critic_work, guideline_work, plan_work, whatif_work
from app.agents.workflow import (
    NOT_AVAILABLE,
    DraftSpec,
    Question,
    render_guidance,
    research,
)
from app.db.enums import (
    AgentName,
    AgentRunStatus,
    AnalysisFeature,
    AnalysisStatus,
    ReportKind,
    ReviewPriority,
)
from app.db.models import AgentRun, AnalysisRun, Report
from app.llm.gateway import Gateway
from app.prompts.schemas.reports import UnderwritingDraft
from app.rag.store import RagStore, get_rag_store
from app.services import report_writer
from app.services.report_writer import ConditionDraft, ReportDraft

# What the snapshot shows, from stored results (ref -> label). Missing ones are left out.
SNAPSHOT = (
    ("income.candidate_monthly_income", "candidate_monthly_income"),
    ("assets.documented_assets", "documented_assets"),
    ("assets.funds_to_close", "funds_to_close"),
    ("assets.funds_shortfall", "funds_shortfall"),
    ("assets.monthly_obligations", "monthly_obligations"),
    ("assets.front_end_ratio", "front_end_ratio"),
    ("assets.dti", "dti"),
    ("assets.dti_with_overtime", "dti_with_overtime"),
    ("assets.ltv", "ltv"),
    ("credit.representative_score", "representative_score"),
)
NOTE = (
    "Draft written by the agents from stored results. Every figure comes from a stored "
    "calculation; nothing here is a decision."
)


def snapshot(dossier: Dossier) -> dict[str, str]:
    out = {"borrower": dossier.borrower, "case": dossier.case_ref}
    for ref, label in SNAPSHOT:
        fact = dossier.fact(ref)
        if fact is not None:
            out[label] = fact.value
    return out


def questions(findings: list[CodedFinding], config: AgentsConfig) -> list[Question]:
    """One question per topic (``research_questions``), for the findings it covers."""
    by_question: dict[str, list[str]] = {}
    for f in findings:
        question = config.research_question(f.topic)
        if question and f.draft.priority != ReviewPriority.INFORMATION:
            by_question.setdefault(question, []).append(f.id)
    return [Question(",".join(ids), q, "guidelines") for q, ids in by_question.items()]


def spec_for(
    dossier: Dossier, findings: list[CodedFinding], research_output: dict[str, Any] | None
) -> DraftSpec:
    guidance = render_guidance(research_output)
    case = f"{dossier.case_ref}: {dossier.borrower}"
    rendered_findings = render_findings(findings)
    dossier_text = dossier.render()

    def variables(fixes: str) -> dict[str, Any]:
        return {
            "case": case,
            "dossier": dossier_text,
            "findings": rendered_findings,
            "guidance": guidance,
            "fixes": fixes,
        }

    return DraftSpec(
        task="underwriting_writer",
        prompt_id="uw-writer@1",
        output_model=UnderwritingDraft,
        variables=variables,
        evidence=f"{dossier_text}\n\nFindings:\n{rendered_findings}\n\nGuidance:\n{guidance}",
        allowed=dossier.allowed_numbers(rendered_findings, guidance),
        known_refs=dossier.refs() | {f.id for f in findings},
        known_findings={f.id for f in findings},
    )


def sections(
    dossier: Dossier,
    findings: list[CodedFinding],
    draft: dict[str, Any] | None,
    research_output: dict[str, Any] | None,
) -> dict[str, Any]:
    refs = research_output.get("references", []) if research_output else None
    out: dict[str, Any] = {
        "snapshot": snapshot(dossier),
        "guideline_references": (
            [{"passage_id": r["passage_id"], "summary": r["summary"]} for r in refs]
            if refs is not None
            else NOT_AVAILABLE
        ),
        "automated_findings_comparison": None,
        "note": NOTE,
    }
    if research_output is not None and "what_if" in research_output:
        # Scenarios the what-if analyst tried: each with its figures and their working, and none
        # of them a stored result.
        out["what_if_scenarios"] = research_output["what_if"]
    if draft is None:
        out.update(
            conflicts=[], missing_information=[NOT_AVAILABLE], potential_risks=[NOT_AVAILABLE]
        )
        return out
    out["conflicts"] = [
        {
            "title": c["title"],
            "detail": c["detail"],
            "evidence": [_evidence(dossier, findings, r) for r in c["evidence_refs"]],
        }
        for c in draft.get("conflicts", [])
    ]
    out["missing_information"] = draft.get("missing_information", [])
    out["potential_risks"] = draft.get("potential_risks", [])
    return out


def _evidence(dossier: Dossier, findings: list[CodedFinding], ref: str) -> dict[str, Any]:
    finding = next((f for f in findings if f.id == ref), None)
    if finding is not None:
        return dict(finding.draft.evidence[0])
    fact = dossier.fact(ref)
    if fact is not None and fact.evidence:
        return {k: v for k, v in fact.evidence.items() if k != "id"}
    return {"type": "rule", "id": ref}


def agentic_setup(
    dossier: Dossier, findings: list[CodedFinding], store: RagStore, config: AgentsConfig
) -> AgenticSetup:
    """Underwriting's Supervisor and sub-agents, as the graph takes them."""
    return AgenticSetup(
        dossier=dossier,
        findings=findings,
        store=store,
        default_tasks=default_plan(questions(findings, config)),
        planner=plan_work,
        workers={GUIDELINE: guideline_work, WHATIF: whatif_work},
        gaps=find_gaps,
        notes=working_notes,
        merge=merge_research,
        critic=critic_work,
    )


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
    gateway: Gateway | None = None,
    store: RagStore | None = None,
    progress: ProgressFn | None = None,
    inputs: dict[str, Any] | None = None,
) -> Report:
    """Run the graph (or one agent of it again, or a stopped run carried on) and write the next
    report version.

    ``resume`` carries a run on from its last checkpoint (give the run, or the case's newest is
    used) without repeating the steps that finished. ``progress(stage, fraction)`` is told as each
    step starts. ``inputs`` is what ``ensure_inputs`` did (the analyses it ran), kept in the
    report's guardrail results. Flushes; the caller commits.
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
    findings = build_findings(dossier, config)
    store = store or get_rag_store()
    agentic = (
        agentic_setup(dossier, findings, store, config)
        if config.graph.agentic_underwriting
        else None
    )

    async def researcher() -> tuple[dict[str, Any], dict[str, Any]]:
        return await research(
            questions(findings, config),
            store=store,
            gateway=gateway,
            concurrency=config.researcher_concurrency,
        )

    async def finalize(state: GraphState) -> uuid.UUID:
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

    ctx = AgentContext(
        session=session,
        run=active_run,
        config=config,
        gateway=gateway,
        research=researcher,
        make_spec=lambda research_output: spec_for(dossier, findings, research_output),
        finalize=finalize,
        progress=progress,
        agentic=agentic,
    )
    final = await run_graph(ctx, rerun=rerun, previous=previous, resume=resume)
    report = await session.get(Report, uuid.UUID(str(final["report_id"])))
    assert report is not None  # finalize wrote it
    return report
