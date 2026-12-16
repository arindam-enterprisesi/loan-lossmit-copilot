"""The loss mitigation Supervisor and the research step that runs it (Feature Design 8.5).

The Supervisor is an agent whose tools are the three sub-agents (docs.langchain.com/oss/python/
langchain/multi-agent/subagents) and a code ``coverage`` tool:

    ask_guide_researcher   ask_regulation_researcher   ask_whatif_analyst   coverage

It plans over the items code listed (``LmCase``); each sub-agent tool checks its task in code before
the sub-agent runs (``subagent.check_task``). When the Supervisor has finished, code decides: if no
sub-agent produced a checked result, the fixed tasks (``default_lm_plan``) run instead; then every
result is merged into the Researcher's report (``merge_lm_research``). The Supervisor states
nothing itself: its words are not used.
"""

from __future__ import annotations

import asyncio
from typing import Any

from langchain.tools import ToolRuntime, tool

from app.agents.common.context import render_working_notes
from app.agents.common.invoke import make_agent, run_agent
from app.agents.common.logged import logged
from app.agents.common.research import GUIDELINE, WHATIF
from app.agents.common.state import AgentResult
from app.agents.loss_mitigation.case import (
    REGULATION,
    SEARCHERS,
    default_lm_plan,
    find_lm_gaps,
    lm_working_notes,
    merge_lm_research,
    render_items,
    with_rule_references,
)
from app.agents.loss_mitigation.guide_researcher import ask_guide_researcher, guide_work
from app.agents.loss_mitigation.regulation_researcher import (
    ask_regulation_researcher,
    regulation_work,
)
from app.agents.loss_mitigation.state import LmContext, LmToolContext
from app.agents.loss_mitigation.subagent import Work, run_task
from app.agents.loss_mitigation.whatif_analyst import ask_whatif_analyst, whatif_work
from app.agents.tools import ToolContext
from app.agents.tools.output import ToolOutput
from app.db.enums import AgentName, AgentRunName

PROMPT_ID = "lm-supervisor@2"
WORKERS: dict[str, Work] = {
    GUIDELINE: guide_work,
    REGULATION: regulation_work,
    WHATIF: whatif_work,
}


class ResearchFailed(Exception):
    """Every sub-agent task failed, so there is no research to report."""


@tool("coverage", response_format="content_and_artifact")
async def coverage(runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    List what the researchers have not covered yet.

    It names the items no researcher has been asked about, and the items asked about for which
    no supporting passage was found, with a line for each task done so far. Call it once, after
    your first calls. It takes no arguments and changes nothing.
    """
    ctx = runtime.context
    assert isinstance(ctx, LmToolContext) and ctx.case is not None
    results = ctx.task_results
    searched = {
        i for r in results if r["task"]["agent"] in SEARCHERS for i in r["task"]["findings"]
    }
    unasked = [i.id for i in ctx.case.items if i.id not in searched]
    gaps = find_lm_gaps(results)
    notes = render_working_notes(
        lm_working_notes(results, gaps), ctx.config.context.max_notes_chars
    )
    lines = [
        "not asked about yet: " + (", ".join(unasked) or "none"),
        "asked about, no supporting passage found: " + (", ".join(gaps) or "none"),
        "done so far:",
        notes,
    ]
    return "\n".join(lines), ToolOutput(
        data={"unasked": unasked, "gaps": gaps},
        summary=f"{len(unasked)} not asked, {len(gaps)} without a passage",
    )


TOOLS = [ask_guide_researcher, ask_regulation_researcher, ask_whatif_analyst, coverage]


async def _supervise(ctx: LmContext, tool_ctx: LmToolContext) -> AgentResult:
    agent, user = make_agent(
        "supervisor",
        PROMPT_ID,
        {"items": render_items(ctx.case.items)},
        TOOLS,
        max_steps=ctx.config.tools.steps_for("supervisor"),
        # One call per task it may give out: the task cap is what bounds it (``check_task``).
        max_calls_per_turn=ctx.config.graph.max_lm_research_tasks,
    )
    result = await run_agent(agent, user, tool_ctx)
    tasks = [r["task"] for r in tool_ctx.task_results]
    return {"tasks": tasks, "dropped": []}, result.info


def merged(ctx: LmContext, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The Researcher's report from every task's checked result, plus the passages the reached
    options' conditions cite and the items no passage was found for."""
    found = with_rule_references(
        merge_lm_research(results, ctx.store), ctx.store, ctx.rule_passages
    )
    gaps = find_lm_gaps(results)
    return {**found, "unsupported": {i.id: i.question for i in ctx.case.items if i.id in gaps}}


async def supervised_research(ctx: LmContext, failed: dict[str, str]) -> dict[str, Any] | None:
    """Run the Supervisor, then merge what its sub-agents found. ``failed`` collects what failed."""
    tool_ctx = ctx.tool_context(AgentRunName.SUPERVISOR)
    await logged(
        ctx.session,
        ctx.run,
        AgentRunName.SUPERVISOR,
        lambda: _supervise(ctx, tool_ctx),
        failed,
        lock=ctx.lock,
    )
    source = "supervisor"
    if not any(r["ok"] for r in tool_ctx.task_results):
        # No usable sub-agent result (no plan, an unusable one, every task failed): the fixed tasks.
        tasks = default_lm_plan(ctx.case.items)[: ctx.config.graph.max_lm_research_tasks]
        await asyncio.gather(*(run_task(tool_ctx, t, WORKERS[t["agent"]]) for t in tasks))
        source = "default"
    results = tool_ctx.task_results
    for result in results:
        if not result["ok"] and result["error"]:
            failed[result["label"]] = result["error"]

    async def work() -> tuple[dict[str, Any], dict[str, Any]]:
        if results and not any(r["ok"] for r in results):
            raise ResearchFailed("every sub-agent task failed")
        research = merged(ctx, results)
        research["plan"] = {
            "source": source,
            "rounds": 1,
            "tasks": [r["task"] for r in results],
        }
        return research, {}  # code only: no model call of its own

    return await logged(ctx.session, ctx.run, AgentName.RESEARCHER, work, failed, lock=ctx.lock)
