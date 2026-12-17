"""The what-if analyst: a sub-agent that runs the investor's rules again with one thing changed,
and the tool that lets the Supervisor ask it (docs.langchain.com/oss/python/langchain/multi-agent/
subagents).

    prompt       lm-whatif-analyst@5
    tools        rules_what_if, get_waterfall_option
    answer       a ``WhatIfNote``; code keeps only scenarios whose figures the tool returned

The analyst must run ``rules_what_if`` before it answers: the middleware reminds it once.
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import WHATIF, executed_calls, validate_whatif_note
from app.agents.common.skills import render_skills, select
from app.agents.common.state import AgentResult
from app.agents.loss_mitigation.case import render_items
from app.agents.loss_mitigation.state import LmToolContext
from app.agents.loss_mitigation.subagent import (
    Change,
    check_task,
    counts,
    report_of,
    run_task,
)
from app.agents.tools import ToolContext, get_waterfall_option, rules_what_if
from app.agents.tools.output import ToolOutput
from app.llm.tasks import clean_text
from app.prompts.schemas.research import WhatIfNote

PROMPT_ID = "lm-whatif-analyst@5"
RUN_THE_RULES = (
    "You have not called rules_what_if, so there is no scenario to describe yet. Call it now with "
    "one change."
)


async def whatif_work(ctx: LmToolContext, task: dict[str, Any]) -> AgentResult:
    """Try the change with the rules tool, then describe the scenarios in the tool's own figures."""
    assert ctx.case is not None
    skills = select("whatif_analyst", str(task["change"]))
    agent, user = make_agent(
        "whatif_analyst",
        PROMPT_ID,
        {
            "task": clean_text(task["ask"]),
            "items": render_items(ctx.case.items, task["findings"]),
            "skills": render_skills(skills),
        },
        [rules_what_if, get_waterfall_option],
        WhatIfNote,
        tier=ctx.tier,
        max_steps=ctx.config.tools.steps_for("whatif_analyst"),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
        require_tool="rules_what_if",
        reminder=RUN_THE_RULES,
    )
    result = await run_agent(agent, user, ctx)
    scenarios, removed = validate_whatif_note(
        result.output,
        executed=executed_calls(result.messages),
        allowed=ctx.computed_numbers | ctx.allowed_numbers,
    )
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": [{**s, "change": task["change"]} for s in scenarios],
        "removed": removed,
    }
    info = {**result.info, "skills": [s.id for s in skills]} if skills else result.info
    return {**output, **counts(result.usage)}, info


class AskWhatIfArgs(BaseModel):
    items: list[str] = Field(
        min_length=1,
        description='Item IDs that begin with "option:", from the items you were given.',
    )
    ask: str = Field(min_length=3, description="What to try, in one short sentence.")
    change: Change = Field(description='The kind of change: "budget" or "hardship_duration".')


def _audit(args: dict[str, Any]) -> dict[str, Any]:
    return {
        "items": args.get("items"),
        "change": args.get("change"),
        "ask_length": len(str(args.get("ask", ""))),
    }


@tool(
    "ask_whatif_analyst",
    args_schema=AskWhatIfArgs,
    response_format="content_and_artifact",
    extras={"audit": _audit},
)
async def ask_whatif_analyst(
    items: list[str], ask: str, change: Change, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Ask the what-if analyst to run the investor's rules again with one thing changed.

    It tries the change with the rules tool and describes each hypothetical result. Give it item
    IDs that begin with "option:", what to try, and the kind of change: "budget" (a different
    monthly surplus or income) or "hardship_duration". Nothing is stored and no status changes. It
    returns a short report; the figures are checked by code.
    """
    ctx = runtime.context
    assert isinstance(ctx, LmToolContext)
    task = check_task(ctx, WHATIF, items, ask, change)
    result = await run_task(ctx, task, whatif_work)
    return report_of(result), ToolOutput(
        data={"label": result["label"], "ok": result["ok"]}, summary=report_of(result)
    )
