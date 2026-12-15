"""The personal loan underwriting copilot, on the same graph as the mortgage one.

    code: checks and findings -> Supervisor -> policy researcher and what-if analyst
          -> Writer -> Critic -> code checks -> a draft credit memo with suggested conditions

The memo is a draft. A person accepts, edits or rejects each condition, signs the memo off and
records the outcome. Nothing here decides, recommends or predicts one.
"""

from __future__ import annotations

import functools
import re
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.dossier import Dossier
from app.agents.findings import CodedFinding, render_findings
from app.agents.graph import AgentContext, AgenticSetup, GraphState, ProgressFn, run_graph
from app.agents.pl_case import (
    PlCase,
    build_case,
    build_dossier,
    build_findings,
    policy_store,
    prepare_policy_store,
)
from app.agents.research import (
    GUIDELINE,
    WHATIF,
    find_gaps,
    merge_research,
    research_record,
    working_notes,
)
from app.agents.subagents import pl_critic_work, pl_plan_work, pl_policy_work, pl_whatif_work
from app.agents.workflow import DraftSpec, render_guidance
from app.db.enums import AnalysisFeature, AnalysisStatus, ReviewPriority
from app.db.models import Case, Report
from app.llm.gateway import Gateway
from app.prompts.schemas.reports import PlDraft
from app.services import pl_memo, pl_underwriting, report_writer
from app.services.credit_policy import get_pack
from app.services.report_writer import ConditionDraft
from app.settings import get_settings

NARRATIVE = ("summary", "strengths", "points_to_review", "questions")
_COUNTED = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten)\b(?:\s+[a-z-]+){0,2}?\s+"
    r"(findings?|matters?|checks?|points?|issues?|items?|exceptions?|conditions?|areas?)\b",
    re.IGNORECASE,
)


def without_counts(text: str) -> str:
    """Drop any sentence in which the model counted what is on the file. Code does the counting,
    and the model's count has been wrong."""
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text) if not _COUNTED.search(s))


def _narrative(draft: dict[str, Any]) -> dict[str, Any]:
    lists = {k: [t for t in map(without_counts, draft[k]) if t] for k in NARRATIVE[1:]}
    return {"summary": without_counts(draft["summary"]), **lists}


def spec_for(
    dossier: Dossier, findings: list[CodedFinding], research_output: dict[str, Any] | None
) -> DraftSpec:
    guidance = render_guidance(research_output)
    case = f"{dossier.case_ref}: personal loan, Barbados, BBD"
    rendered = render_findings(findings) or "(no findings: every check is within policy)"
    dossier_text = dossier.render()

    def variables(fixes: str) -> dict[str, Any]:
        return {
            "case": case,
            "dossier": dossier_text,
            "findings": rendered,
            "guidance": guidance,
            "fixes": fixes,
        }

    return DraftSpec(
        task="underwriting_writer",
        prompt_id="pl-writer@1",
        output_model=PlDraft,
        variables=variables,
        evidence=f"{dossier_text}\n\nFindings:\n{rendered}\n\nGuidance:\n{guidance}",
        allowed=dossier.allowed_numbers(rendered, guidance),
        known_refs=dossier.refs() | {f.id for f in findings},
        known_findings={f.id for f in findings},
    )


def default_tasks(findings: list[CodedFinding]) -> list[dict[str, Any]]:
    """What runs if the Supervisor cannot plan: the policy behind each failed check."""
    return [
        {
            "findings": [f.id],
            "agent": GUIDELINE,
            "ask": f"What does the policy say about this: {f.draft.title}?",
        }
        for f in findings
        if f.code.startswith("R-")
    ]


def agentic_setup(case: PlCase, config: AgentsConfig) -> AgenticSetup:
    return AgenticSetup(
        dossier=case.dossier,
        findings=case.findings,
        store=policy_store(),
        default_tasks=default_tasks(case.findings),
        planner=pl_plan_work,
        workers={
            GUIDELINE: functools.partial(_with_case, work=pl_policy_work, case=case),
            WHATIF: functools.partial(_with_case, work=pl_whatif_work, case=case),
        },
        gaps=find_gaps,
        notes=working_notes,
        merge=merge_research,
        critic=pl_critic_work,
    )


async def _with_case(
    ctx: AgentContext, task: dict[str, Any], *, work: Any, case: PlCase
) -> tuple[dict[str, Any], dict[str, Any]]:
    result: tuple[dict[str, Any], dict[str, Any]] = await work(ctx, case, task)
    return result


async def run_pl_underwriting(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    config: AgentsConfig | None = None,
    gateway: Gateway | None = None,
    progress: ProgressFn | None = None,
) -> Report:
    """Run the copilot and write the next version of the credit memo. Flushes; the caller commits.

    With models switched off (``PIPELINE_LLM=fake``) the memo is the figures and checks alone."""
    config = config or get_agents_config()
    case = await session.get(Case, case_id)
    if case is None:
        raise LookupError(f"case {case_id} does not exist")
    pl_underwriting.require_unlocked(case)
    assessment = await pl_underwriting.refresh(session, case)
    pack = get_pack()
    run = await report_writer.start_run(
        session,
        case_id,
        AnalysisFeature.PERSONAL_LOAN,
        created_by=user_id,
        config_versions={
            "agents": {"version": config.version, "label": config.label},
            "credit_policy": {
                "name": "bb_personal_loan",
                "version": pack.version,
                "label": "illustrative",
                "hash": pack.content_hash,
            },
        },
    )
    findings = build_findings(assessment)

    async def write(
        narrative: dict[str, Any] | None,
        conditions: list[ConditionDraft],
        research: dict[str, Any],
        guardrails: dict[str, Any],
    ) -> uuid.UUID:
        report = await pl_memo.write_memo(
            session,
            case,
            run,
            assessment,
            narrative=narrative,
            findings=[f.draft for f in findings],
            conditions=conditions,
            research=research,
            guardrails=guardrails,
        )
        await report_writer.finish_run(session, run, AnalysisStatus.SUCCEEDED)
        return report.id

    if gateway is None and get_settings().pipeline_llm == "fake":
        report_id = await write(None, [], {}, {"narrative": "models are switched off"})
    else:
        borrower = ", ".join(case.borrower_names or []) or case.title
        dossier = build_dossier(case_id, case.case_ref, borrower, assessment)
        agent_case = build_case(dossier, findings, assessment.facts.inputs)
        if gateway is None:  # a test's scripted gateway has no embeddings model
            await prepare_policy_store()

        async def finalize(state: GraphState) -> uuid.UUID:
            draft = state["draft"]
            return await write(
                _narrative(draft) if draft else None,
                [
                    ConditionDraft(text=c["text"], priority=ReviewPriority(c["priority"]))
                    for c in (draft or {}).get("conditions", [])
                ],
                state["research"] or {},
                {
                    **state["guardrails"],
                    "narrative": "written" if draft else "not available",
                    "agents_failed": state["failed"],
                    **research_record(state["research"]),
                },
            )

        async def no_classic_researcher() -> tuple[dict[str, Any], dict[str, Any]]:
            raise RuntimeError("the personal loan copilot always plans its research")

        ctx = AgentContext(
            session=session,
            run=run,
            config=config,
            gateway=gateway,
            research=no_classic_researcher,
            make_spec=lambda research_output: spec_for(dossier, findings, research_output),
            finalize=finalize,
            progress=progress,
            agentic=agentic_setup(agent_case, config),
        )
        final = await run_graph(ctx)
        report_id = uuid.UUID(str(final["report_id"]))
    report = await session.get(Report, report_id)
    assert report is not None  # written above
    return report
