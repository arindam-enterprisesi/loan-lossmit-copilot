"""The Supervisor and the research step of the graph (Feature Design 6.5).

The Supervisor is a ``create_agent`` agent whose tools are its sub-agents (docs.langchain.com/oss/
python/langchain/multi-agent/subagents): ``ask_guideline_researcher`` and ``ask_whatif_analyst``,
plus ``coverage``, a code tool that lists the findings still without a supporting passage.

    system prompt   supervisor@2
    tools           ask_guideline_researcher, ask_whatif_analyst, coverage
    answer          none: its last reply is not used. Only the sub-agents' checked results are.

Models propose and code disposes: a sub-agent tool refuses an unknown finding, a repeated task and
a task over the limit, and every sub-agent answer is checked before it is kept. If the Supervisor
produced no task at all (it failed, or only asked for things code refused), code runs the fixed
research questions as the tasks instead (``default_plan``). Then code merges the results into the
Researcher's report.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.logged import logged
from app.agents.common.nodes import report
from app.agents.common.research import default_plan, find_gaps, merge_research
from app.agents.common.state import AgentResult, ReportContext, ReportState
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolOutput
from app.agents.underwriting.case import findings_of, findings_text, questions
from app.agents.underwriting.guideline_researcher import (
    ask_guideline_researcher,
    guideline_work,
)
from app.agents.underwriting.subagent import Work, run_task
from app.agents.underwriting.whatif_analyst import ask_whatif_analyst, whatif_work
from app.db.enums import AgentName, AgentRunName

PROMPT_ID = "supervisor@2"
# The classic Researcher's work: () -> (output, call info), the fixed questions put to the
# guideline assistant. ``run.py`` builds it.
Classic = Callable[[], Awaitable[AgentResult]]
WORKERS: dict[str, tuple[AgentRunName, Work]] = {
    "guideline_researcher": (AgentRunName.GUIDELINE_RESEARCHER, guideline_work),
    "whatif_analyst": (AgentRunName.WHATIF_ANALYST, whatif_work),
}


class ResearchFailed(Exception):
    """Every sub-agent task failed, so there is no research to report."""


class CoverageArgs(BaseModel):
    findings: list[str] | None = Field(
        default=None, description="Only these finding IDs; leave it out to check all of them."
    )


@tool("coverage", args_schema=CoverageArgs, response_format="content_and_artifact")
async def coverage(
    runtime: ToolRuntime[ToolContext], findings: list[str] | None = None
) -> tuple[str, ToolOutput]:
    """
    List the findings that were researched and still have no supporting guideline passage.

    Code reads the sub-agents' checked results, so call it after the sub-agents have answered.
    It also says how many tasks are left under the limit. A finding with a gap may be asked about
    once more, in different words, while tasks are left.
    """
    ctx = runtime.context
    gaps = [g for g in find_gaps(ctx.task_results) if findings is None or g in findings]
    limit = ctx.config.graph.max_research_tasks
    left = max(limit - len(ctx.task_results), 0)
    text = (
        f"Without a supporting passage: {', '.join(gaps)}."
        if gaps
        else "Every researched finding has a supporting passage."
    ) + f" Tasks left: {left} of {limit}."
    return text, ToolOutput(data={"gaps": gaps, "tasks_left": left}, summary=text)


def _rounds(messages: list[AnyMessage]) -> int:
    """How many turns of the Supervisor handed work to a sub-agent (and had it run): the plan, then
    any follow-up."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    return max(
        1,
        sum(
            1
            for m in messages
            if isinstance(m, AIMessage)
            and any(c["name"].startswith("ask_") and c["id"] in answered for c in m.tool_calls)
        ),
    )


async def supervise(ctx: ReportContext, parent: ToolContext) -> tuple[AgentResult, int]:
    """Run the Supervisor over the findings. The sub-agents' results land in
    ``parent.task_results``. Returns (output and call info for the run log, rounds)."""
    assert ctx.dossier is not None
    agent, user = make_agent(
        AgentRunName.SUPERVISOR.value,
        PROMPT_ID,
        {"findings": findings_text(findings_of(ctx.dossier, ctx.config), ctx.config)},
        [ask_guideline_researcher, ask_whatif_analyst, coverage],
        max_steps=ctx.config.tools.steps_for(AgentRunName.SUPERVISOR.value),
        # One call per task of the round, and the coverage call.
        max_calls_per_turn=ctx.config.graph.max_research_tasks + 1,
    )
    result = await run_agent(agent, user, parent)
    usage = parent.usage
    output = {
        "tasks": len(parent.task_results),
        "tool_calls": usage.tool_calls,
        "exhausted": usage.exhausted,
    }
    return (output, result.info), _rounds(result.messages)


async def run_default_tasks(ctx: ReportContext, parent: ToolContext) -> None:
    """The fixed research questions as sub-agent tasks, side by side up to the configured limit."""
    assert ctx.dossier is not None
    tasks = default_plan(questions(findings_of(ctx.dossier, ctx.config), ctx.config))
    gate = asyncio.Semaphore(ctx.config.graph.research_concurrency)

    async def one(task: dict[str, Any]) -> None:
        agent, work = WORKERS[task["agent"]]
        async with gate:
            await run_task(parent, agent, task, work)

    await asyncio.gather(*(one(t) for t in tasks[: ctx.config.graph.max_research_tasks]))


async def agentic_research(ctx: ReportContext, failed: dict[str, str]) -> dict[str, Any] | None:
    """The Supervisor's research, merged. Records the Supervisor and the Researcher in the run log;
    each sub-agent records itself. None when the Researcher failed."""
    assert ctx.dossier is not None
    parent = ctx.tool_context(
        AgentRunName.SUPERVISOR, allowed_numbers=set(ctx.dossier.allowed_numbers())
    )
    rounds = 1

    async def supervising() -> AgentResult:
        nonlocal rounds
        done, rounds = await supervise(ctx, parent)
        return done

    await logged(ctx.session, ctx.run, AgentRunName.SUPERVISOR, supervising, failed, lock=ctx.lock)
    source = "supervisor"
    if not parent.task_results:  # no usable task: the fixed questions
        await run_default_tasks(ctx, parent)
        source, rounds = "default", 1
    results = parent.task_results
    for result in results:
        if not result["ok"] and result["error"]:
            failed[result["label"]] = result["error"]

    async def merging() -> AgentResult:
        if results and not any(r["ok"] for r in results):
            raise ResearchFailed("every sub-agent task failed")
        merged = merge_research(results, ctx.store)
        merged["plan"] = {"source": source, "rounds": rounds, "tasks": [r["task"] for r in results]}
        return merged, {}  # code only: no model call of its own

    return await logged(ctx.session, ctx.run, AgentName.RESEARCHER, merging, failed, lock=ctx.lock)


def make_research_node(classic: Classic | None = None) -> Any:
    """The graph's ``research`` node. ``classic`` is the fixed-questions Researcher, used when
    ``graph.agentic_underwriting`` is off."""

    async def research_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
        ctx = runtime.context
        await report(ctx, "research")
        previous = state["previous"]
        if state["rerun"] not in (None, AgentName.RESEARCHER.value) and "researcher" in previous:
            return {"research": previous["researcher"]}  # a re-run of the Writer or the Critic
        failed = dict(state["failed"])
        if ctx.config.graph.agentic_underwriting:
            research = await agentic_research(ctx, failed)
        else:
            assert classic is not None, "the fixed questions need a classic Researcher"
            research = await logged(
                ctx.session, ctx.run, AgentName.RESEARCHER, classic, failed, lock=ctx.lock
            )
        return {"research": research, "failed": failed}

    return research_node
