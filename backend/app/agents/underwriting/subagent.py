"""What the Supervisor's two sub-agent tools have in common (docs.langchain.com/oss/python/
langchain/multi-agent/subagents: a sub-agent wrapped as a tool).

A sub-agent tool does four things, in this order: code checks the task the Supervisor asked for
(``check_task``), the sub-agent runs with a tool context of its own (``sub_context``), its answer is
checked by code and recorded in the run log (``run_task``), and only a short text goes back to the
Supervisor. The checked result is kept in ``ToolContext.task_results``, in call order, for the
Researcher's report; the Supervisor never writes anything that reaches the report itself.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from app.agents.common.dossier import Dossier
from app.agents.common.escalate import run_routed
from app.agents.common.research import MAX_ASK_CHARS
from app.agents.common.state import AgentResult
from app.agents.tools.context import ToolContext, Usage
from app.agents.tools.output import ToolError
from app.agents.underwriting.case import findings_of
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text

Work = Callable[[ToolContext, dict[str, Any]], Awaitable[AgentResult]]


def check_task(
    ctx: ToolContext, agent: AgentRunName, findings: list[str], ask: str
) -> dict[str, Any]:
    """The task, if it is one code accepts; else a ``ToolError`` the Supervisor can read. Nothing
    it was given is echoed back."""
    known = [f.id for f in findings_of(_dossier(ctx), ctx.config)]
    ids = list(dict.fromkeys(findings))
    text = clean_text(ask)
    if not ids or any(f not in known for f in ids):
        raise ToolError(f"findings: give IDs of the case's findings, which are {', '.join(known)}")
    if not text:
        raise ToolError("ask: say what to look into")
    if len(text) > MAX_ASK_CHARS:
        raise ToolError(f"ask: keep it under {MAX_ASK_CHARS} characters")
    limit = ctx.config.graph.max_research_tasks
    if len(ctx.task_results) >= limit:
        raise ToolError(f"the limit of {limit} research tasks is reached; do not ask for more")
    if any(
        r["task"]["agent"] == agent.value and r["task"]["ask"].lower() == text.lower()
        for r in ctx.task_results
    ):
        raise ToolError("that task was already asked; ask in different words or stop")
    return {"findings": ids, "agent": agent.value, "ask": text}


def sub_context(parent: ToolContext, agent: AgentRunName, findings: list[str]) -> ToolContext:
    """A tool context of this sub-agent's own: what one agent retrieved is not another's to cite.
    The session lock and the what-if numbering are shared with the rest of the run."""
    return replace(
        parent,
        agent=agent,
        scope=",".join(findings),
        sources=None,
        allowed_numbers=set(parent.allowed_numbers),
        retrieved=set(),
        computed_numbers=set(),
        usage=Usage(),
        prompt_id="",
        task_results=[],
    )


def counts(ctx: ToolContext) -> dict[str, Any]:
    """What a sub-agent's run cost, for its output in the run log."""
    usage = ctx.usage
    return {
        "steps": usage.model_calls,
        "exhausted": usage.exhausted,
        "tool_calls": usage.tool_calls,
    }


async def run_task(
    parent: ToolContext, agent: AgentRunName, task: dict[str, Any], work: Work
) -> dict[str, Any]:
    """Run one accepted task as a sub-agent and keep its result: ``{"task", "label", "ok",
    "error", "output"}``. The slot is taken before the sub-agent starts, so tasks asked in one turn
    count against the limit together. A failure is recorded in the run log, never raised."""
    assert parent.run is not None  # a Researcher's tools always belong to a run
    label = f"{task['agent']}:{','.join(task['findings'])}"
    result: dict[str, Any] = {
        "task": task,
        "label": label,
        "ok": False,
        "error": "did not finish",
        "output": None,
    }
    parent.task_results.append(result)
    failed: dict[str, str] = {}
    output = await run_routed(
        parent.session,
        parent.run,
        agent,
        routing=parent.routing,
        context=lambda tier: replace(sub_context(parent, agent, task["findings"]), tier=tier),
        work=lambda own: work(own, task),
        failed=failed,
        label=label,
        lock=parent.lock,
    )
    result.update(ok=output is not None, error=failed.get(label), output=output)
    return result


def _dossier(ctx: ToolContext) -> Dossier:
    if ctx.dossier is None:
        raise ToolError("there is no case file to research")
    return ctx.dossier
