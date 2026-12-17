"""The what-if analyst: a sub-agent that tries changes on the stored asset analysis with a tool and
describes how the stored ratios would move. The Supervisor calls it as a tool,
``ask_whatif_analyst``.

    system prompt   whatif-analyst@2
    tools           what_if (all the arithmetic is the service's, with its working)
    answer          WhatIfNote, which code checks before anything reaches the report
                    (``validate_whatif_note``): a figure the tool did not return cannot be cited

Docs: docs.langchain.com/oss/python/langchain/multi-agent/subagents.
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import executed_calls, validate_whatif_note
from app.agents.common.state import AgentResult
from app.agents.tools import what_if
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from app.agents.underwriting.case import findings_of, slices
from app.agents.underwriting.subagent import check_task, counts, run_task
from app.db.enums import AgentRunName
from app.prompts.schemas.research import WhatIfNote

AGENT = AgentRunName.WHATIF_ANALYST
PROMPT_ID = "whatif-analyst@2"


async def whatif_work(ctx: ToolContext, task: dict[str, Any]) -> AgentResult:
    """Try what-if changes with the tool, then describe the scenarios in the tool's own figures.
    ``ctx`` is this sub-agent's own context (``sub_context``)."""
    assert ctx.dossier is not None
    findings = findings_of(ctx.dossier, ctx.config)
    agent, user = make_agent(
        AGENT.value,
        PROMPT_ID,
        {
            "task": task["ask"],
            "finding": slices(ctx.dossier, findings, task["findings"], ctx.config),
        },
        [what_if],
        WhatIfNote,
        tier=ctx.tier,
        max_steps=ctx.config.tools.steps_for(AGENT.value),
        max_calls_per_turn=ctx.config.tools.max_calls_per_step,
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
        "scenarios": scenarios,
        "removed": removed,
    }
    return {**output, **counts(ctx)}, result.info


class AskWhatIfAnalyst(BaseModel):
    findings: list[str] = Field(description='IDs of the findings this is for, for example ["F1"].')
    ask: str = Field(
        description="What to try, in one sentence: a smaller loan, a debt paid off, another income."
    )


@tool(
    "ask_whatif_analyst",
    args_schema=AskWhatIfAnalyst,
    response_format="content_and_artifact",
    extras={"audit": lambda args: {"findings": args.get("findings", [])}},
)
async def ask_whatif_analyst(
    findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Ask the what-if analyst how the stored ratios would move if something changed.

    It tries changes on the stored asset analysis (a smaller loan, a debt paid off, another
    income) with a calculation tool and describes each scenario in the tool's own figures. Use it
    only for findings about ratios, funds or obligations. It answers with an error if a finding ID
    is unknown, if the task repeats an earlier one or if the limit of tasks is reached.
    """
    ctx = runtime.context
    task = check_task(ctx, AGENT, findings, ask)
    result = await run_task(ctx, AGENT, task, whatif_work)
    label = ", ".join(task["findings"])
    if not result["ok"]:
        return f"The what-if analyst could not finish the task for {label}.", ToolOutput()
    output = result["output"]
    text = (
        f"What-if analyst for {label}: {len(output['scenarios'])} scenarios kept, "
        f"{len(output['removed'])} removed by the checks."
    )
    return text, ToolOutput(data={"task": task}, summary=text)
