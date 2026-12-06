"""The loss mitigation recommendation's agents (Feature Design 8.5), after the rules ran in code.

    report = await run_lm_agents(session, run)                         # on a waterfall run
    report = await run_lm_agents(session, run, rerun=AgentName.WRITER)  # one agent again
    report = await run_lm_agents(session, run, resume=True)            # a stopped run, carried on

The rules (``services.recommendation_runs``) decide every condition's status and compute the lender
view; the agents only explain them. With ``graph.agentic_lm`` a Supervisor plans over the items
code lists, an investor guide researcher, a Regulation X researcher and a what-if analyst look
into them with their own tools and skills, and the Writer and a Critic with tools follow. With it
off, the classic Researcher takes each reached option's rule passage and asks the guideline
assistant the configured Regulation X questions. Either way code writes each option and its status,
and the report is written on the waterfall's own run, so ``GET .../latest`` shows the waterfall and
its report together. No words of the hardship letter reach any agent here: categories, months and
line IDs only (Feature Design 7.7).

Each checkpoint is committed, so a run that stops partway keeps its finished steps. With the report
the research and report stage records are written, carrying the fingerprints taken before the run
read its inputs (``services.case_stages``), so a change made meanwhile leaves them out of date.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.dossier import LM_FEATURES, Dossier, build_dossier
from app.agents.final_wording import CaseWording, tidy_lines, why_withheld, withhold
from app.agents.findings import build_findings
from app.agents.graph import AgentContext, AgenticSetup, GraphState, ProgressFn, run_graph
from app.agents.lm_checks import LmCheck
from app.agents.lm_research import (
    GUIDELINE,
    REGULATION,
    WHATIF,
    LmCase,
    build_items,
    default_lm_plan,
    find_lm_gaps,
    lm_working_notes,
    merge_lm_research,
)
from app.agents.research import research_record
from app.agents.skills import get_skills
from app.agents.subagents import (
    lm_critic_work,
    lm_guideline_work,
    lm_plan_work,
    lm_regulation_work,
    lm_whatif_work,
)
from app.agents.tools.lm import hardship_categories, hardship_lines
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
    CaseStageOutcome,
    PipelineStage,
    ReportKind,
    Role,
    WaterfallStatus,
)
from app.db.models import AgentRun, AnalysisRun, LoanRecord, Report
from app.llm.checks import numbers_in
from app.llm.gateway import Gateway
from app.llm.tasks import clean_text
from app.prompts.schemas.reports import LmDraftV2
from app.rag.case_facts import facts_for_case
from app.rag.store import RagStore, get_rag_store
from app.services import case_stages, hardship_runs, report_writer
from app.services.completeness_runs import latest_view
from app.services.config_versions import record_config_versions
from app.services.hardship import corrected
from app.services.lm_pipeline_config import LoadedPipelineConfig, get_pipeline_config
from app.services.report_writer import ReportDraft
from app.services.reports import load_waterfall_view

NOTE = (
    "Draft written by the agents from the rules' results. The rules mark which options have "
    "their conditions met; nothing here is a decision. Final terms are to be calculated under "
    "the investor's own method."
)
NOT_REACHED_REASON = "Not reached: the investor's order stopped at an earlier option."
NOT_FOUND = "No supporting passage was found for: "


def render_waterfall(options: list[Any]) -> tuple[str, list[str]]:
    rows: list[str] = []
    passages: list[str] = []
    for o in options:
        rows.append(f"- option {o.order_no}: {o.option.value} | status {o.status.value}")
        for c in o.conditions:
            values = ", ".join(f"{k} {v}" for k, v in (c.get("values") or {}).items())
            rows.append(
                f"  - {c.get('label')} | {c.get('status')} | values: {values or '-'} | "
                f"passage {c.get('passage_id')}"
            )
            if o.status.value != "not_reached" and c.get("passage_id"):
                passages.append(str(c["passage_id"]))
    return "\n".join(clean_text(r) for r in rows), list(dict.fromkeys(passages))


async def _nothing_overridden(
    session: AsyncSession, case_id: uuid.UUID, options: Sequence[Any], profile: Any
) -> bool:
    """Whether no person has replaced a rule result, a checklist result or a hardship value."""
    checklist = await latest_view(session, case_id)
    return not (
        any(o.overridden for o in options)
        or (checklist is not None and any(i.effective == "overridden" for i in checklist.items()))
        or (profile is not None and corrected(profile))
    )


def render_hardship(profile: Any) -> str:
    """The profile as the Writer and the Critic read it: categories, months, confirmation state
    and line IDs. No quote, stated wording or timeline (Feature Design 7.7)."""
    if profile is None:
        return "(no hardship profile)"
    rows = hardship_lines(hardship_categories(profile))
    rows.append(f"- confirmed by a person: {'yes' if profile.confirmed_at else 'no'}")
    return "\n".join(rows)


def rule_references(store: RagStore, passage_ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for pid in passage_ids:
        passage = store.passage(pid)
        if passage is not None:
            out.append(
                {
                    "passage_id": pid,
                    "summary": f"{passage.heading}: {passage.text}",
                    "for": ["waterfall"],
                    "label": passage.label,
                    "source": f"{passage.source_title}, {passage.heading}",
                }
            )
    return out


def with_rule_references(
    found: dict[str, Any], store: RagStore, passage_ids: list[str]
) -> dict[str, Any]:
    """The research with the passages the reached options' conditions cite, which code reads from
    the guideline index in this run, ahead of what the researchers found."""
    references = {r["passage_id"]: r for r in rule_references(store, passage_ids)}
    for ref in found["references"]:
        held = references.get(ref["passage_id"])
        if held is None:
            references[ref["passage_id"]] = ref
        else:
            held["for"] = list(dict.fromkeys([*held["for"], *ref["for"]]))
    return {**found, "references": list(references.values())}


def option_entries(
    options: Sequence[Any],
    draft: dict[str, Any] | None,
    references: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The report's options, in the investor's order and never ranked. Code writes the option and
    the status that counts; the reason is the Writer's, or "not available" if it was removed."""
    reasons: dict[str, str] = {}
    for item in (draft or {}).get("option_reasons", []):
        if item["reason"].strip():
            reasons.setdefault(item["option"], item["reason"])
    retrieved = {r["passage_id"] for r in references}
    entries = []
    for o in options:
        name = o.option.value
        reached = o.status != WaterfallStatus.NOT_REACHED
        cited = [c.get("passage_id") for c in o.conditions]
        cited += [r["passage_id"] for r in references if f"option:{name}" in r["for"]]
        entries.append(
            {
                "option": name,
                "status": o.status.value,
                "reason": reasons.get(name, NOT_AVAILABLE) if reached else NOT_REACHED_REASON,
                "passage_ids": (
                    [p for p in dict.fromkeys(cited) if p and p in retrieved] if reached else []
                ),
            }
        )
    return entries


def scenario_entries(research_output: dict[str, Any], label: str) -> list[dict[str, Any]]:
    """The what-if scenarios as the report keeps them, each one saying it is hypothetical."""
    entries = []
    for s in research_output.get("what_if", []):
        explanation = s["explanation"]
        if label not in explanation.lower():
            explanation = f"{label.capitalize()}: {explanation}"
        entries.append(
            {
                "label": s["label"],
                "change": s.get("change"),
                "explanation": explanation,
                "figures": s["figures"],
            }
        )
    return entries


def _scenario_numbers(research_output: dict[str, Any]) -> set[Decimal]:
    texts = [
        text
        for s in research_output.get("what_if", [])
        for f in s["figures"]
        for text in (str(f["value"]), str(f["working"]))
    ]
    return numbers_in(*texts)


async def _lm_case(
    session: AsyncSession,
    case_id: uuid.UUID,
    options: Sequence[Any],
    pipeline: LoadedPipelineConfig,
) -> LmCase:
    """The items the research is planned over, from the waterfall, the checklist and the loan."""
    checklist = await latest_view(session, case_id)
    completeness = checklist.result.overall_status.value if checklist else "needs_review"
    months = await session.scalar(
        sa.select(LoanRecord.months_delinquent).where(LoanRecord.case_id == case_id)
    )
    items = build_items(
        [(o.option.value, o.status.value) for o in options],
        pipeline.config.regulation_topics,
        completeness,
        None if months is None else Decimal(months),
    )
    return LmCase(tuple(items), completeness)


def _setup(
    dossier: Dossier,
    case: LmCase,
    store: RagStore,
    config: AgentsConfig,
    rule_passages: list[str],
    stored_numbers: set[Decimal],
) -> AgenticSetup:
    """Loss mitigation's Supervisor and sub-agents, as the graph takes them."""
    return AgenticSetup(
        dossier=dossier,
        store=store,
        default_tasks=default_lm_plan(case.items),
        planner=lambda ctx, n, notes, only: lm_plan_work(ctx, case, n, notes, only),
        workers={
            GUIDELINE: lambda ctx, task: lm_guideline_work(ctx, case, task),
            REGULATION: lambda ctx, task: lm_regulation_work(ctx, case, task),
            WHATIF: lambda ctx, task: lm_whatif_work(ctx, case, task),
        },
        gaps=find_lm_gaps,
        notes=lm_working_notes,
        merge=lambda results, found: {
            **with_rule_references(merge_lm_research(results, found), found, rule_passages),
            "unsupported": {i.id: i.question for i in case.items if i.id in find_lm_gaps(results)},
        },
        critic=lm_critic_work,
        allowed_numbers=frozenset(stored_numbers),
        task_limit=config.graph.max_lm_research_tasks,
    )


async def _fingerprints(
    session: AsyncSession, case_id: uuid.UUID, rerun: AgentName | None
) -> dict[str, str]:
    """What the pass is about to write from. A Writer or Critic re-run uses the stored research, so
    its report is recorded against that research; with no research record there is none to write
    against, and nothing is returned."""
    ran_research = rerun in (None, AgentName.RESEARCHER)
    if ran_research:
        research = await case_stages.fingerprint(session, case_id, PipelineStage.RESEARCH)
    else:
        record = await case_stages.newest_record(session, case_id, PipelineStage.RESEARCH)
        if record is None:
            return {}
        research = record.input_fingerprint
    found = {
        "research": research,
        "report": await case_stages.report_fingerprint(session, case_id, research),
    }
    if ran_research:
        found["ran"] = PipelineStage.RESEARCH.value
    return found


async def _record_stages(
    session: AsyncSession,
    run: AnalysisRun,
    state: GraphState,
    report_id: uuid.UUID,
    pipeline_run_id: uuid.UUID | None,
) -> None:
    """The research and report stage records. A part an agent could not write is listed with the
    record; the report is still done."""
    fingerprints = state.get("fingerprints") or {}
    if not fingerprints:
        return
    missing = sorted(state["failed"])
    detail = {"not_available": missing} if missing else None
    if fingerprints.get("ran") == PipelineStage.RESEARCH.value:
        await case_stages.append_record(
            session,
            run.case_id,
            PipelineStage.RESEARCH,
            CaseStageOutcome.DONE,
            fingerprints["research"],
            pipeline_run_id=pipeline_run_id,
            output_run_id=run.id,
            detail=detail,
        )
    await case_stages.append_record(
        session,
        run.case_id,
        PipelineStage.REPORT,
        CaseStageOutcome.DONE,
        fingerprints["report"],
        pipeline_run_id=pipeline_run_id,
        output=("report", report_id),
        detail=detail,
    )


async def run_lm_agents(
    session: AsyncSession,
    run: AnalysisRun,
    *,
    rerun: AgentName | None = None,
    resume: bool = False,
    config: AgentsConfig | None = None,
    gateway: Gateway | None = None,
    store: RagStore | None = None,
    progress: ProgressFn | None = None,
    pipeline_run_id: uuid.UUID | None = None,
) -> Report:
    """Write the next report version on this waterfall run (or carry a stopped run on from its
    last checkpoint with ``resume``). Commits with each checkpoint; the caller commits the rest.
    ``pipeline_run_id`` names the pipeline pass the report is written in, if any."""
    config = config or get_agents_config()
    store = store or get_rag_store()
    # Taken before anything is read. A resumed run keeps the ones it started with, in its state.
    fingerprints = {} if resume else await _fingerprints(session, run.case_id, rerun)
    previous: dict[str, dict[str, Any]] = {}
    if rerun is not None and not resume:
        rows = (
            await session.execute(
                sa.select(AgentRun)
                .where(AgentRun.run_id == run.id, AgentRun.status == AgentRunStatus.SUCCEEDED)
                .order_by(AgentRun.attempt)
            )
        ).scalars()
        previous = {row.agent.value: row.output or {} for row in rows}

    pipeline = get_pipeline_config()
    skills = get_skills()
    dossier: Dossier = await build_dossier(
        session, run.case_id, LM_FEATURES, skip_codes=config.skip_codes
    )
    findings = build_findings(dossier, config)
    view = await load_waterfall_view(session, run)
    waterfall_text, rule_passages = render_waterfall(view.options)
    hardship = await hardship_runs.latest(session, run.case_id)
    hardship_text = render_hardship(hardship.profile if hardship else None)
    wording = CaseWording(
        change_suggestions=tuple(pipeline.config.change_suggestions),
        documented_expenses=tuple(pipeline.config.documented_expense_patterns),
        nothing_overridden=await _nothing_overridden(
            session, run.case_id, view.options, hardship.profile if hardship else None
        ),
    )
    case_facts = await facts_for_case(session, Role.LOSS_MITIGATION, run.case_id)
    dossier_text = dossier.render()
    case = f"{dossier.case_ref}: {dossier.borrower}"
    statuses = {o.option.value: o.status.value for o in view.options}
    topics = pipeline.config.regulation_topics
    agentic = None
    if config.graph.agentic_lm:
        agentic = _setup(
            dossier,
            await _lm_case(session, run.case_id, view.options, pipeline),
            store,
            config,
            rule_passages,
            dossier.allowed_numbers(waterfall_text, hardship_text, *case_facts),
        )
        await record_config_versions(session, [pipeline.use(), skills.use()])
        run.config_versions = {**run.config_versions, "skills": skills.use().as_json()}

    async def researcher() -> tuple[dict[str, Any], dict[str, Any]]:
        found, info = await research(
            [Question("regulation_x", t.question, "regulation_x") for t in topics],
            case_facts=case_facts,
            store=store,
            gateway=gateway,
            concurrency=config.researcher_concurrency,
        )
        return with_rule_references(found, store, rule_passages), info

    def make_spec(research_output: dict[str, Any] | None) -> DraftSpec:
        found = research_output or {}
        unsupported = [NOT_FOUND + q for q in found.get("unsupported", {}).values()]

        def guidance_of(output: dict[str, Any]) -> str:
            lines = [render_guidance(output), *(clean_text(f"- {u}") for u in unsupported)]
            return "\n".join(lines)

        guidance = guidance_of(found)
        stored = dossier.allowed_numbers(
            waterfall_text, guidance_of({**found, "what_if": []}), hardship_text, *case_facts
        )
        scenario = _scenario_numbers(found)
        refs = {r["passage_id"] for r in found.get("references", [])} | set(rule_passages)
        what_if_refs = {f["ref"] for s in found.get("what_if", []) for f in s["figures"]}
        known_refs = dossier.refs() | {f.id for f in findings} | what_if_refs
        known_findings = {f.id for f in findings}

        def variables(fixes: str) -> dict[str, Any]:
            return {
                "case": case,
                "dossier": dossier_text,
                "waterfall": waterfall_text,
                "hardship": hardship_text,
                "guidance": guidance,
                "fixes": fixes,
            }

        evidence = (
            f"{dossier_text}\n\nWaterfall:\n{waterfall_text}\n\nHardship:\n{hardship_text}"
            f"\n\nGuidance:\n{guidance}"
        )
        return DraftSpec(
            task="lm_writer",
            prompt_id="lm-writer@5",
            output_model=LmDraftV2,
            variables=variables,
            evidence=evidence,
            allowed=stored | numbers_in(guidance) | scenario,
            known_refs=known_refs,
            known_findings=known_findings,
            pillar=LmCheck(
                statuses=statuses,
                claims=pipeline.config.option_claims,
                label=pipeline.config.hypothetical_label,
                scenario_only=frozenset(scenario - stored),
                retrieved=frozenset(refs),
                sources=frozenset(s.id for s in store.source_info()),
                known_refs=frozenset(known_refs),
                known_findings=frozenset(known_findings),
                wording=wording,
            ),
        )

    async def finalize(state: GraphState) -> uuid.UUID:
        draft = state["draft"]
        found = state["research"] or {}
        references = found.get("references", [])
        written = draft or {}
        facts = list(found.get("facts_to_check", []))
        facts += [NOT_FOUND + q for q in found.get("unsupported", {}).values()]
        sections: dict[str, Any] = {
            "lender_view": written.get("lender_view", NOT_AVAILABLE),
            "borrower_situation": written.get("borrower_situation", NOT_AVAILABLE),
            "options": option_entries(view.options, draft, references),
            "missing_information": written.get("missing_information", [NOT_AVAILABLE]),
            "compliance_points": written.get("compliance_points", [NOT_AVAILABLE]),
            "items_for_human_review": written.get("items_for_human_review", [NOT_AVAILABLE]),
            "guideline_references": [
                {"passage_id": r["passage_id"], "summary": r["summary"]} for r in references
            ],
            "facts_to_check": facts,
            "scenarios": scenario_entries(found, pipeline.config.hypothetical_label),
            "note": NOTE,
        }
        checks_record: dict[str, Any] = {
            **state["guardrails"],
            "agents_failed": state["failed"],
            **research_record(state["research"]),
        }
        # Once more over everything about to be stored, whichever agent or field it came from.
        reason = why_withheld(config.extra_blocked_words, wording)
        sections, held = withhold(sections, reason)
        sections["facts_to_check"] = tidy_lines(sections["facts_to_check"])
        checks_record, held_record = withhold(checks_record, reason, "checks_record")
        checks_record["removed"] = [*checks_record.get("removed", []), *held, *held_record]
        report = await report_writer.write_report(
            session,
            run,
            ReportKind.LM_RECOMMENDATION,
            ReportDraft(
                sections=sections,
                findings=[f.draft for f in findings],
                conditions=[],
                guardrail_results=checks_record,
            ),
        )
        await _record_stages(session, run, state, report.id, pipeline_run_id)
        return report.id

    ctx = AgentContext(
        session=session,
        run=run,
        config=config,
        gateway=gateway,
        research=researcher,
        make_spec=make_spec,
        finalize=finalize,
        progress=progress,
        agentic=agentic,
    )
    final = await run_graph(
        ctx,
        rerun=rerun,
        previous=previous,
        resume=resume,
        commit=True,
        fingerprints=fingerprints,
    )
    report = await session.get(Report, uuid.UUID(str(final["report_id"])))
    assert report is not None  # finalize wrote it
    return report
