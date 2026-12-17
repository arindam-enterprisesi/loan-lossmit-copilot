"""What the Supervisor's sub-agent tools have in common (docs: "wrap sub-agents as tools").

Each sub-agent tool takes the findings it is for and what to ask. Code checks both before any model
runs (a known finding, a task not asked before, a limit on tasks in one run), runs the sub-agent
under the run log, and hands the Supervisor a short text. The checked result is kept in
``ToolContext.task_results`` for ``merge_research``: the Supervisor never writes into the report.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic import BaseModel, Field

from app.agents.common.escalate import run_routed
from app.agents.common.research import MAX_ASK_CHARS
from app.agents.tools.context import ToolContext, Usage
from app.agents.tools.output import ToolError, ToolOutput
from app.db.enums import AgentRunName
from app.llm.tasks import clean_text

Task = dict[str, Any]  # {"findings": ["F1"], "agent": "guideline_researcher", "ask": "..."}
# A sub-agent's work: (its own context, the task) -> (output for the report, call info).
Work = Callable[[ToolContext, Task], Awaitable[tuple[dict[str, Any], dict[str, Any]]]]


class AskArgs(BaseModel):
    """What the Supervisor gives a sub-agent."""

    findings: list[str] = Field(
        min_length=1, max_length=8, description="IDs of the findings this is for, such as F1."
    )
    ask: str = Field(
        min_length=3,
        max_length=MAX_ASK_CHARS,
        description="One short question or topic: a rule to look up, or what loan terms to try. "
        "Never a figure from the case.",
    )


def audit_ask(args: dict[str, Any]) -> dict[str, Any]:
    """The audit trail keeps the finding IDs and the length of the ask, never its words."""
    return {"findings": args.get("findings"), "ask_length": len(str(args.get("ask", "")))}


@dataclass
class TaskBook:
    """The tasks of one run: which findings exist, what was asked, and how many may still be.

    One per run (built when the Supervisor starts), so the limit is per run. Tool calls of one
    turn run side by side, so ``reserve`` takes its place before any await."""

    known: set[str]
    limit: int
    tasks: list[Task] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)  # why a task was refused, for the plan record

    def reserve(self, agent: str, findings: Sequence[str], ask: str) -> Task:
        try:
            return self._reserve(agent, findings, ask)
        except ToolError as exc:
            self.dropped.append(str(exc))
            raise

    def _reserve(self, agent: str, findings: Sequence[str], ask: str) -> Task:
        wanted = list(dict.fromkeys(findings))
        unknown = [f for f in wanted if f not in self.known]
        if unknown:
            raise ToolError(
                f"no such finding: {', '.join(clean_text(f)[:20] for f in unknown[:5])}; "
                "use the finding IDs in your list"
            )
        question = clean_text(ask)
        if not question:
            raise ToolError("the ask is empty")
        if any(t["agent"] == agent and t["ask"].lower() == question.lower() for t in self.tasks):
            raise ToolError("this was already asked; use the earlier result")
        if len(self.tasks) >= self.limit:
            raise ToolError(f"at most {self.limit} research tasks in one run: no more can be asked")
        task: Task = {"findings": wanted, "agent": agent, "ask": question}
        self.tasks.append(task)
        return task


def own_context(base: ToolContext, agent: AgentRunName, task: Task) -> ToolContext:
    """The context of one sub-agent run: what it retrieves and tallies is its own, the session
    lock, the stored figures and the what-if numbering are shared with the run."""
    return replace(
        base,
        agent=agent,
        scope=",".join(task["findings"]),
        retrieved=set(),
        computed_numbers=set(),
        usage=Usage(),
        prompt_id="",
        task_results=[],
    )


def counts(ctx: ToolContext) -> dict[str, Any]:
    """What a sub-agent used, for its output in the run log."""
    usage = ctx.usage
    return {
        "steps": usage.model_calls,
        "exhausted": usage.exhausted,
        "tool_calls": usage.tool_calls,
    }


# --- the wrapper's body ------------------------------------------------------------------------


async def execute_task(
    base: ToolContext, agent: AgentRunName, task: Task, work: Work
) -> dict[str, Any]:
    """Run one sub-agent task under the run log and return its checked result in the shape the
    merge reads: ``{"task", "label", "ok", "error", "output"}``. A sub-agent that fails is
    recorded, never raised."""
    assert base.run is not None  # a run always has its analysis run
    label = f"{agent.value}:{','.join(task['findings'])}"
    failed: dict[str, str] = {}
    output = await run_routed(
        base.session,
        base.run,
        agent,
        routing=base.routing,
        context=lambda tier: replace(own_context(base, agent, task), tier=tier),
        work=lambda own: work(own, task),
        failed=failed,
        label=label,
        lock=base.lock,
    )
    return {
        "task": task,
        "label": label,
        "ok": output is not None,
        "error": failed.get(label),
        "output": output,
    }


async def run_task(
    base: ToolContext,
    book: TaskBook,
    agent: AgentRunName,
    args: AskArgs,
    work: Work,
    describe: Callable[[dict[str, Any]], str],
) -> tuple[str, ToolOutput]:
    """A sub-agent tool's body: check the ask, run the sub-agent, keep its checked result for the
    merge (``base.task_results``) and give the Supervisor a short answer."""
    task = book.reserve(agent.value, args.findings, args.ask)
    result = await execute_task(base, agent, task, work)
    base.task_results.append(result)
    base.task_results.sort(
        key=lambda r: book.tasks.index(r["task"])
    )  # call order, not finish order
    covers = ",".join(task["findings"])
    output = result["output"]
    if output is None:
        return (
            f"{agent.value} could not complete this task for {covers} ({result['error']}).",
            ToolOutput(summary=f"{agent.value} failed for {covers}"),
        )
    return describe(output), ToolOutput(
        data={"findings": task["findings"]},
        summary=f"{agent.value} done for {covers}",
        evidence_refs=tuple(r["passage_id"] for r in output.get("references", ())),
    )
