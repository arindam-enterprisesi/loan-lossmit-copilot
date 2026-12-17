"""The what-if analyst: a sub-agent that tries other loan terms with the case's own calculator and
describes how the figures move.

    ask_whatif_analyst (the tool the Supervisor sees)
        -> whatif_work: create_agent with ``loan_what_if``
        -> code checks the note (``validate_whatif_note``, ``with_open_checks``)

Every figure comes from the tool with its working; a scenario survives only if it cites figures
the tool returned (rule 1).
"""

from __future__ import annotations

from functools import partial
from typing import Any

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import (
    executed_calls,
    validate_whatif_note,
    with_open_checks,
)
from app.agents.personal_banking.case import PlCase
from app.agents.personal_banking.tasks import (
    AskArgs,
    Task,
    TaskBook,
    audit_ask,
    counts,
    run_task,
)
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text
from app.prompts.schemas.research import WhatIfNote

TASK = AgentRunName.WHATIF_ANALYST.value
PROMPT_ID = "pl-whatif-analyst@2"


async def whatif_work(
    ctx: ToolContext, task: Task, *, case: PlCase
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Try what-if changes with the tool, then describe the scenarios in the tool's own figures.
    ``ctx`` is this run of the sub-agent's own context."""
    tools = ctx.config.tools
    agent, user = make_agent(
        TASK,
        PROMPT_ID,
        {"task": clean_text(task["ask"]), "finding": case.slice(task["findings"])},
        [case.what_if],
        WhatIfNote,
        tier=ctx.tier,
        max_steps=tools.steps_for(TASK),
        max_calls_per_turn=tools.max_calls_per_step,
    )
    result = await run_agent(agent, user, ctx)
    executed = executed_calls(result.messages)
    scenarios, removed = validate_whatif_note(
        result.output, executed=executed, allowed=ctx.computed_numbers | ctx.allowed_numbers
    )
    with_open_checks(scenarios, executed)
    output = {
        "scope": task["findings"],
        "ask": task["ask"],
        "scenarios": scenarios,
        "removed": removed,
    }
    return {**output, **counts(ctx)}, result.info


def describe(output: dict[str, Any]) -> str:
    return (
        f"what-if analyst for {','.join(output['scope'])}: "
        f"{len(output['scenarios'])} scenarios described."
    )


def ask_whatif_analyst_tool(case: PlCase, book: TaskBook) -> BaseTool:
    """The sub-agent as a tool for the Supervisor. Built per run, like the policy researcher's."""

    @tool(
        "ask_whatif_analyst",
        args_schema=AskArgs,
        response_format="content_and_artifact",
        extras={"audit": audit_ask},
    )
    async def ask_whatif_analyst(
        findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
    ) -> tuple[str, ToolOutput]:
        """
        Ask the what-if analyst to try other loan terms and describe how the figures move.

        Use it only for findings about the debt service ratio, money left each month, unsecured
        borrowing, the amount or the term. Give the IDs of the findings it is for and one short
        description of what to try, such as a smaller amount or a longer term. It answers with
        how many scenarios it described; the figures, with their working, are kept for the
        report. A finding ID that is not in your list, a task asked twice, or more tasks than a
        run allows is refused.
        """
        return await run_task(
            runtime.context,
            book,
            AgentRunName.WHATIF_ANALYST,
            AskArgs(findings=findings, ask=ask),
            partial(whatif_work, case=case),
            describe,
        )

    return ask_whatif_analyst
