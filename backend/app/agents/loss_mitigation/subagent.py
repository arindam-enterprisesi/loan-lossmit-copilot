"""What the three sub-agent tools share: checking a task, running it and recording the result.

A sub-agent is wrapped as a tool for the Supervisor (docs.langchain.com/oss/python/langchain/
multi-agent/subagents). The wrapper in each researcher's file calls ``check_task`` (code decides
whether the task is usable), then ``run_task`` (the sub-agent runs, code checks what it wrote, the
run log records it) and gives the Supervisor a short report. Only the sub-agent's final, checked
result goes back: its tool calls stay in the audit trail.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, Literal

from app.agents.common.escalate import run_routed
from app.agents.common.research import WHATIF
from app.agents.common.state import AgentResult
from app.agents.loss_mitigation.case import validate_lm_plan
from app.agents.loss_mitigation.state import LmToolContext
from app.agents.tools.context import Usage
from app.agents.tools.output import ToolError
from app.db.enums import AgentRunName
from app.llm.routing import Tier
from app.prompts.schemas.research import LmResearchTask, LmSupervisorDecision

Work = Callable[[LmToolContext, dict[str, Any]], Awaitable[AgentResult]]
Change = Literal["budget", "hardship_duration"]


def label_of(task: dict[str, Any]) -> str:
    return f"{task['agent']}:{','.join(task['findings'])}"


def check_task(
    ctx: LmToolContext, agent: str, items: list[str], ask: str, change: Change | None
) -> dict[str, Any]:
    """The task a tool call asks for, if code finds it usable; otherwise a ``ToolError`` the
    Supervisor can read. The same bounds as ``validate_lm_plan``: known items its agent covers, an
    ask of usable length (one with decision wording is replaced by the standard question), no
    repeats, and no more tasks than ``graph.max_lm_research_tasks``."""
    assert ctx.case is not None
    decision = LmSupervisorDecision(
        tasks=[LmResearchTask(items=items, agent=agent, ask=ask, change=change)]
    )
    tasks, dropped = validate_lm_plan(decision, ctx.case.items, limit=1)
    if not tasks:
        raise ToolError("this task cannot be used: " + "; ".join(dropped).replace("task 1", "it"))
    task = tasks[0]
    key = (task["agent"], task["ask"].lower(), task["change"])
    if key in ctx.claimed:
        raise ToolError("this task repeats an earlier task")
    if len(ctx.claimed) >= ctx.task_limit:
        raise ToolError(f"over the limit of {ctx.task_limit} tasks for this run")
    ctx.claimed.add(key)  # before any await: tools called side by side are counted one by one
    return task


async def run_task(ctx: LmToolContext, task: dict[str, Any], work: Work) -> dict[str, Any]:
    """Run one checked task as its sub-agent, and add its result (``task``, ``label``, ``ok``,
    ``error``, ``output``) to ``ctx.task_results``. A failure is recorded in the run log and in the
    result; it never reaches the Supervisor as an exception."""
    assert ctx.run is not None
    agent = AgentRunName(task["agent"])
    label = label_of(task)

    def mine(tier: Tier | None) -> LmToolContext:
        return replace(
            ctx,
            agent=agent,
            scope=",".join(task["findings"]),
            prompt_id="",
            usage=Usage(),
            retrieved=set(),
            computed_numbers=set(),
            allowed_numbers=set(ctx.allowed_numbers),
            sources=None,
            task_results=[],
            claimed=set(),
            tier=tier,
        )

    failed: dict[str, str] = {}
    async with ctx.slots:
        output = await run_routed(
            ctx.session,
            ctx.run,
            agent,
            routing=ctx.routing,
            context=mine,
            work=lambda own: work(own, task),
            failed=failed,
            label=label,
            lock=ctx.lock,
        )
    result = {
        "task": task,
        "label": label,
        "ok": output is not None,
        "error": failed.get(label),
        "output": output,
    }
    ctx.task_results.append(result)
    return result


def report_of(result: dict[str, Any]) -> str:
    """What the Supervisor reads of a result: IDs and counts only."""
    who = result["label"]
    if not result["ok"]:
        return f"{who}: the sub-agent failed ({result['error']}); nothing to report."
    out = result["output"]
    if result["task"]["agent"] == WHATIF:
        return f"{who}: {len(out['scenarios'])} scenarios, {len(out['removed'])} removed by checks."
    return (
        f"{who}: {len(out['references'])} passages cited, {len(out['gaps'])} gaps, "
        f"{len(out['removed'])} removed by checks."
    )


def counts(usage: Usage) -> dict[str, Any]:
    return {
        "steps": usage.model_calls,
        "exhausted": usage.exhausted,
        "tool_calls": usage.tool_calls,
    }
