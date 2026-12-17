"""The Regulation X researcher: a sub-agent that searches Regulation X only, and the tool that
lets the Supervisor ask it (docs.langchain.com/oss/python/langchain/multi-agent/subagents).

    prompt       regulation-researcher@2
    tools        search_passages, get_passage, get_case_facts
    sources      Regulation X ("regulation_x"), nothing else
    answer       a ``GuidelineResearchNote``, then code keeps only what the passages it read support
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import validate_guideline_note
from app.agents.common.skills import render_skills, select
from app.agents.common.state import AgentResult
from app.agents.loss_mitigation.case import REGULATION, render_items
from app.agents.loss_mitigation.state import LmToolContext
from app.agents.loss_mitigation.subagent import check_task, counts, report_of, run_task
from app.agents.tools import ToolContext, get_case_facts, get_passage, search_passages
from app.agents.tools.output import ToolOutput
from app.llm.tasks import clean_text
from app.prompts.schemas.research import GuidelineResearchNote

PROMPT_ID = "regulation-researcher@2"
SOURCES = frozenset({"regulation_x"})


async def regulation_work(ctx: LmToolContext, task: dict[str, Any]) -> AgentResult:
    """Search Regulation X with tools, then report which provisions may apply."""
    assert ctx.case is not None
    ctx.sources = SOURCES
    skills = select("regulation_researcher", ctx.case.completeness)
    agent, user = make_agent(
        "regulation_researcher",
        PROMPT_ID,
        {
            "task": clean_text(task["ask"]),
            "items": render_items(ctx.case.items, task["findings"]),
            "skills": render_skills(skills),
        },
        [search_passages, get_passage, get_case_facts],
        GuidelineResearchNote,
        tier=ctx.tier,
        max_steps=ctx.config.tools.steps_for("regulation_researcher"),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
    )
    result = await run_agent(agent, user, ctx)
    checked, removed = validate_guideline_note(
        result.output, retrieved=ctx.retrieved, store=ctx.store
    )
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    info = {**result.info, "skills": [s.id for s in skills]} if skills else result.info
    return {**output, **counts(result.usage)}, info


class AskRegulationArgs(BaseModel):
    items: list[str] = Field(
        min_length=1,
        description='Item IDs that begin with "topic:", from the items you were given.',
    )
    ask: str = Field(min_length=3, description="One short question or topic to look into.")


def _audit(args: dict[str, Any]) -> dict[str, Any]:
    return {"items": args.get("items"), "ask_length": len(str(args.get("ask", "")))}


@tool(
    "ask_regulation_researcher",
    args_schema=AskRegulationArgs,
    response_format="content_and_artifact",
    extras={"audit": _audit},
)
async def ask_regulation_researcher(
    items: list[str], ask: str, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Ask the Regulation X researcher which provisions may apply to the case's facts.

    It searches Regulation X only, reads the case's own facts and reports which provisions may
    apply and what a person should check. Give it item IDs that begin with "topic:" and one short
    question. It returns a short report; the passages themselves are checked by code.
    """
    ctx = runtime.context
    assert isinstance(ctx, LmToolContext)
    task = check_task(ctx, REGULATION, items, ask, None)
    result = await run_task(ctx, task, regulation_work)
    refs = tuple(r["passage_id"] for r in (result["output"] or {}).get("references", []))
    return report_of(result), ToolOutput(
        data={"label": result["label"], "ok": result["ok"]},
        summary=report_of(result),
        evidence_refs=refs,
    )
