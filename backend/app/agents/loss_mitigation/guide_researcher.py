"""The investor guide researcher: a sub-agent that searches the investor guide only, and the tool
that lets the Supervisor ask it (docs.langchain.com/oss/python/langchain/multi-agent/subagents).

    prompt       lm-guide-researcher@4
    tools        search_passages, get_passage, get_waterfall_option
    sources      the investor guide ("guidelines"), nothing else
    answer       a ``GuidelineResearchNote``, then code keeps only what the passages it read support
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import GUIDELINE, validate_guideline_note
from app.agents.common.skills import render_skills, select_all
from app.agents.common.state import AgentResult
from app.agents.loss_mitigation.case import render_items
from app.agents.loss_mitigation.state import LmToolContext
from app.agents.loss_mitigation.subagent import check_task, counts, report_of, run_task
from app.agents.tools import ToolContext, get_passage, get_waterfall_option, search_passages
from app.agents.tools.output import ToolOutput
from app.llm.tasks import clean_text
from app.prompts.schemas.research import GuidelineResearchNote

PROMPT_ID = "lm-guide-researcher@4"
SOURCES = frozenset({"guidelines"})


async def guide_work(ctx: LmToolContext, task: dict[str, Any]) -> AgentResult:
    """Search the investor guide with tools, then report what the passages read say."""
    assert ctx.case is not None
    ctx.sources = SOURCES
    skills = select_all("guideline_researcher", ctx.case.reached(task["findings"]))
    agent, user = make_agent(
        "guideline_researcher",
        PROMPT_ID,
        {
            "task": clean_text(task["ask"]),
            "items": render_items(ctx.case.items, task["findings"]),
            "skills": render_skills(skills),
        },
        [search_passages, get_passage, get_waterfall_option],
        GuidelineResearchNote,
        tier=ctx.tier,
        max_steps=ctx.config.tools.steps_for("guideline_researcher"),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
    )
    result = await run_agent(agent, user, ctx)
    checked, removed = validate_guideline_note(
        result.output, retrieved=ctx.retrieved, store=ctx.store
    )
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    info = {**result.info, "skills": [s.id for s in skills]} if skills else result.info
    return {**output, **counts(result.usage)}, info


class AskGuideArgs(BaseModel):
    items: list[str] = Field(
        min_length=1,
        description='Item IDs that begin with "option:", from the items you were given.',
    )
    ask: str = Field(min_length=3, description="One short question or topic to look into.")


def _audit(args: dict[str, Any]) -> dict[str, Any]:
    return {"items": args.get("items"), "ask_length": len(str(args.get("ask", "")))}


@tool(
    "ask_guide_researcher",
    args_schema=AskGuideArgs,
    response_format="content_and_artifact",
    extras={"audit": _audit},
)
async def ask_guide_researcher(
    items: list[str], ask: str, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Ask the investor guide researcher to look into reached options.

    It searches the investor guide only, reads the passages it finds and reports which ones
    support what, and what it could not find. Give it item IDs that begin with "option:" and one
    short question. It returns a short report; the passages themselves are checked by code.
    """
    ctx = runtime.context
    assert isinstance(ctx, LmToolContext)
    task = check_task(ctx, GUIDELINE, items, ask, None)
    result = await run_task(ctx, task, guide_work)
    refs = tuple(r["passage_id"] for r in (result["output"] or {}).get("references", []))
    return report_of(result), ToolOutput(
        data={"label": result["label"], "ok": result["ok"]},
        summary=report_of(result),
        evidence_refs=refs,
    )
