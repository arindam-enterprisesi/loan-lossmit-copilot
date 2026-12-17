"""The policy researcher: a sub-agent that searches the credit policy, the Barbados addendum, the
rate sheet and the short summaries of Barbados rules, and reports what they require for a topic.

    ask_policy_researcher (the tool the Supervisor sees)
        -> policy_work: create_agent with search_passages and get_passage
        -> code checks the note (``validate_guideline_note``, ``without_unknown_figures``)

It has no tool that reads the case. A model proposes and code disposes: a reference survives only
if a tool returned its passage in this run and every figure in it is the passage's own (rule 2).
"""

from __future__ import annotations

from functools import partial
from typing import Any

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.research import validate_guideline_note, without_unknown_figures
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
from app.agents.tools.guidelines import get_passage, search_passages
from app.agents.tools.output import ToolOutput
from app.db.enums import AgentRunName
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.prompts.schemas.research import GuidelineResearchNote

TASK = AgentRunName.GUIDELINE_RESEARCHER.value
PROMPT_ID = "pl-researcher@3"


async def policy_work(
    ctx: ToolContext, task: Task, *, case: PlCase
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Search the policy library with tools, then report what the passages read say. ``ctx`` is
    this run of the sub-agent's own context."""
    tools = ctx.config.tools
    agent, user = make_agent(
        TASK,
        PROMPT_ID,
        {
            "task": clean_text(task["ask"]),
            "finding": case.slice(task["findings"]),
            "sections": case.sections,
        },
        [search_passages, get_passage],
        GuidelineResearchNote,
        tier=ctx.tier,
        max_steps=tools.steps_for(TASK),
        max_calls_per_turn=tools.max_calls_per_step,
    )
    result = await run_agent(agent, user, ctx)
    checked, removed = validate_guideline_note(
        result.output, retrieved=ctx.retrieved, store=ctx.store
    )
    read = [p for p in map(ctx.store.passage, ctx.retrieved) if p is not None]
    known = ctx.allowed_numbers | numbers_in(*(f"{p.heading} {p.text}" for p in read))
    without_unknown_figures(checked, removed, known)
    output = {"scope": task["findings"], "ask": task["ask"], **checked, "removed": removed}
    return {**output, **counts(ctx)}, result.info


def describe(output: dict[str, Any]) -> str:
    """What the Supervisor is told: passage IDs and counts, not the researcher's sentences."""
    ids = ", ".join(r["passage_id"] for r in output["references"]) or "none"
    return (
        f"policy researcher for {','.join(output['scope'])}: "
        f"{len(output['references'])} passages cited ({ids}); {len(output['gaps'])} gaps."
    )


def ask_policy_researcher_tool(case: PlCase, book: TaskBook) -> BaseTool:
    """The sub-agent as a tool (docs: "wrap sub-agents as tools"). Built per run, because it
    reads the run's case and counts the run's tasks."""

    @tool(
        "ask_policy_researcher",
        args_schema=AskArgs,
        response_format="content_and_artifact",
        extras={"audit": audit_ask},
    )
    async def ask_policy_researcher(
        findings: list[str], ask: str, runtime: ToolRuntime[ToolContext]
    ) -> tuple[str, ToolOutput]:
        """
        Ask the policy researcher what the credit policy, the Barbados addendum, the rate sheet
        or a Barbados rule requires for a topic.

        Give the IDs of the findings it is for and one short question or topic about a rule,
        never a figure from the case. It answers with the passage IDs it cited and how many gaps
        it found; the passages themselves are kept for the report. A finding ID that is not in
        your list, a task asked twice, or more tasks than a run allows is refused.
        """
        return await run_task(
            runtime.context,
            book,
            AgentRunName.GUIDELINE_RESEARCHER,
            AskArgs(findings=findings, ask=ask),
            partial(policy_work, case=case),
            describe,
        )

    return ask_policy_researcher
