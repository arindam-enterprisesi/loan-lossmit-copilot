"""The agents as a LangGraph graph (Feature Design 6.5, Shared page A).

Underwriting (agentic research):

    plan -> research_task x N -> review -+-> research_task x M -> review -> merge -> write
                                         +-------------------------------> merge -> write

    write -+-> critic -+-> redraft -> guardrails -> finalize
           |           +------------> guardrails -> finalize
           +---------------------------------------> finalize     (no draft: nothing to check)

Loss mitigation (and underwriting with ``graph.agentic_underwriting`` off) keeps the classic
Researcher: ``research -> write -> ...`` with the fixed questions.

* ``plan``: the Supervisor decides which findings need research and which sub-agent does it. Code
  cuts the plan down to what is usable; an empty or unusable plan becomes the fixed questions.
* ``research_task``: one sub-agent task (a guideline researcher or a what-if analyst), run with
  tools. The tasks of a round run side by side (``graph.research_concurrency``).
* ``review``: code finds the findings that still have no supporting passage; only then does the
  Supervisor decide on one follow-up round (``graph.research_rounds``).
* ``merge`` (code) makes the Researcher's report from every task's checked result.
* ``write``, ``critic``, ``redraft`` are the Writer and the Critic (with tools, when agentic). The
  Critic sends the draft back at most once, and the code checks are never overruled.
* ``guardrails`` and ``finalize`` are code.

The state (``app.agents.state.GraphState``) holds only plain data: each agent's output, the checks,
the plan and the results. The database session, the gateway and the other things a step needs
travel in the context, never in the state, so every checkpoint is plain data too. Every pass starts
from a state of its own making (``initial_state``), so a re-run on the same thread never sees what
an earlier pass left.

A step that fails inside an agent does not stop the graph: ``_logged`` records the failure and the
report completes with that part marked "not available" (Feature Design 6.5). A step that fails for
any other reason stops the run with its error; the checkpoints let ``resume`` carry on from the
last step that finished.

LangGraph may be imported only here and in ``app.agents.checkpoint`` (``tests/llm/
test_provider_isolation.py``); a model is only ever called through the gateway.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, TypedDict

from langgraph.checkpoint.base import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.context import render_working_notes
from app.agents.guardrails import blocked_words, strip
from app.agents.state import (
    RESET,
    AgentContext,
    AgenticSetup,
    GraphState,
    ProgressFn,
    initial_state,
)
from app.agents.workflow import (
    NOT_AVAILABLE,
    _logged,
    code_checks,
    critique,
    fixes_text,
    write,
)
from app.db.enums import AgentName, AgentRunName
from app.llm.checks import check_figures

logger = logging.getLogger(__name__)

# The stage each step reports, and how far through the run it leaves the job.
STAGES: dict[str, tuple[str, float]] = {
    "plan": ("planning", 0.1),
    "research": ("researching", 0.25),
    "research_task": ("researching", 0.25),
    "review": ("reviewing", 0.38),
    "merge": ("merging", 0.42),
    "write": ("writing", 0.45),
    "critic": ("checking", 0.6),
    "redraft": ("redrafting", 0.75),
    "guardrails": ("guardrails", 0.85),
    "finalize": ("report", 0.95),
}

__all__ = [
    "STAGES",
    "AgentContext",
    "AgenticSetup",
    "GraphState",
    "ProgressFn",
    "build_graph",
    "initial_state",
    "run_graph",
]


class ResearchFailed(Exception):
    """Every sub-agent task failed, so there is no research to report."""


class TaskInput(TypedDict):
    task: dict[str, Any]


async def _report(ctx: AgentContext, step: str) -> None:
    """Tell the caller which step has started. Progress never goes back, and a failing report
    never fails the run. It is told under the graph's lock, so it never falls in the middle of
    another task's use of the database."""
    if ctx.progress is None:
        return
    stage, value = STAGES[step]
    ctx.progress_floor = max(ctx.progress_floor, value)
    try:
        async with ctx.lock:
            await ctx.progress(stage, ctx.progress_floor)
    except Exception as exc:
        logger.warning("progress report failed run=%s: %s", ctx.run.id, type(exc).__name__)


# --- research: the classic Researcher ----------------------------------------------------------


async def research_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "research")
    failed = dict(state["failed"])
    previous = state["previous"]
    if state["rerun"] in (None, AgentName.RESEARCHER.value) or "researcher" not in previous:
        research = await _logged(
            ctx.session, ctx.run, AgentName.RESEARCHER, ctx.research, failed, lock=ctx.lock
        )
    else:
        research = previous["researcher"]
    return {"research": research, "failed": failed}


async def reuse_research_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    """A re-run of the Writer or the Critic: the Researcher's stored report is used as it is."""
    return {"research": state["previous"]["researcher"]}


# --- research: the Supervisor and the sub-agents -----------------------------------------------


def route_start(state: GraphState) -> str:
    if not state["agentic"]:
        return "research"  # the classic Researcher (it reuses a stored report itself on a re-run)
    reuse = state["rerun"] not in (None, AgentName.RESEARCHER.value) and (
        "researcher" in state["previous"]
    )
    return "reuse_research" if reuse else "plan"


def fan_out(tasks: list[dict[str, Any]]) -> list[Send] | str:
    """One ``research_task`` per task, side by side; no tasks means on to the merge."""
    return [Send("research_task", {"task": t}) for t in tasks] if tasks else "merge"


async def plan_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    setup = ctx.agentic
    assert setup is not None
    await _report(ctx, "plan")
    failed = dict(state["failed"])
    planned = await _logged(
        ctx.session,
        ctx.run,
        AgentRunName.SUPERVISOR,
        lambda: setup.planner(ctx, 1, "(no notes yet)", None),
        failed,
        lock=ctx.lock,
    )
    tasks = planned["tasks"] if planned else []
    source = "supervisor"
    if not tasks:  # no plan, or an unusable one: the fixed tasks
        tasks = setup.default_tasks[: setup.task_limit or ctx.config.graph.max_research_tasks]
        source = "default"
    return {
        "plan": tasks,
        "plan_source": source,
        "round": 1,
        "follow_up": [],
        "task_results": [RESET],
        "failed": failed,
    }


def after_plan(state: GraphState) -> list[Send] | str:
    return fan_out(state["plan"])


async def research_task_node(state: TaskInput, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    setup = ctx.agentic
    assert setup is not None
    task = state["task"]
    await _report(ctx, "research_task")
    label = f"{task['agent']}:{','.join(task['findings'])}"
    failed: dict[str, str] = {}
    worker = setup.workers[task["agent"]]  # the pillar's plan check admits only its own agents
    output = await _logged(
        ctx.session,
        ctx.run,
        AgentRunName(task["agent"]),
        lambda: worker(ctx, task),
        failed,
        label=label,
        lock=ctx.lock,
    )
    return {
        "task_results": [
            {
                "task": task,
                "label": label,
                "ok": output is not None,
                "error": failed.get(label),
                "output": output,
            }
        ]
    }


async def review_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    """Code finds what is still without a supporting passage; only if there is something, and a
    round is left, does the Supervisor decide on one follow-up."""
    ctx = runtime.context
    setup = ctx.agentic
    assert setup is not None
    await _report(ctx, "review")
    results = state["task_results"]
    gaps = setup.gaps(results)
    if state["round"] >= ctx.config.graph.research_rounds or not gaps:
        return {"follow_up": []}
    failed = dict(state["failed"])
    notes = render_working_notes(setup.notes(results, gaps), ctx.config.context.max_notes_chars)
    planned = await _logged(
        ctx.session,
        ctx.run,
        AgentRunName.SUPERVISOR,
        lambda: setup.planner(ctx, state["round"] + 1, notes, set(gaps)),
        failed,
        lock=ctx.lock,
    )
    asked = {(r["task"]["agent"], r["task"]["ask"].lower()) for r in results}
    tasks = [
        t
        for t in (planned["tasks"] if planned else [])
        if (t["agent"], t["ask"].lower()) not in asked  # asking the same again is not a follow-up
    ]
    if not tasks:
        return {"follow_up": [], "failed": failed}
    return {"follow_up": tasks, "round": state["round"] + 1, "failed": failed}


def after_review(state: GraphState) -> list[Send] | str:
    return fan_out(state["follow_up"])


async def merge_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    setup = ctx.agentic
    assert setup is not None
    await _report(ctx, "merge")
    results = state["task_results"]
    failed = dict(state["failed"])
    for result in results:
        if not result["ok"] and result["error"]:
            failed[result["label"]] = result["error"]

    async def work() -> tuple[dict[str, Any], dict[str, Any]]:
        if results and not any(r["ok"] for r in results):
            raise ResearchFailed("every sub-agent task failed")
        merged = setup.merge(results, setup.store)
        merged["plan"] = {
            "source": state["plan_source"],
            "rounds": state["round"],
            "tasks": [r["task"] for r in results],
        }
        return merged, {}  # code only: no model call of its own

    research = await _logged(
        ctx.session, ctx.run, AgentName.RESEARCHER, work, failed, lock=ctx.lock
    )
    return {"research": research, "failed": failed}


# --- the Writer and the Critic -----------------------------------------------------------------


async def write_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "write")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    previous = state["previous"]
    draft = previous.get("writer")
    run_writer = state["rerun"] != AgentName.CRITIC.value or "writer" not in previous
    if run_writer or draft is None:
        draft = await _logged(
            ctx.session,
            ctx.run,
            AgentName.WRITER,
            lambda: write(spec, "(none)", ctx.gateway),
            failed,
            lock=ctx.lock,
        )
    return {"draft": draft, "failed": failed}


def after_write(state: GraphState) -> str:
    """No draft means nothing to check: the report is written without that part."""
    return "finalize" if state["draft"] is None else "critic"


async def critic_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "critic")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    first = state["draft"]
    assert first is not None  # ``after_write`` sends a missing draft straight to finalize
    issues = code_checks(spec, first, ctx.config)
    setup = ctx.agentic
    if setup is not None:
        reading = lambda: setup.critic(ctx, spec, first, issues)  # noqa: E731
    else:
        reading = lambda: critique(spec, first, issues, ctx.gateway)  # noqa: E731
    verdict = await _logged(ctx.session, ctx.run, AgentName.CRITIC, reading, failed, lock=ctx.lock)
    return {"issues": issues, "critic": verdict, "failed": failed}


def after_critic(state: GraphState) -> str:
    """Back to the Writer once if the Critic returned fixes, or if the Critic could not run but
    the code checks found something. Otherwise on to the guardrails."""
    verdict = state["critic"]
    if (verdict and verdict["verdict"] == "fix") or (verdict is None and state["issues"]):
        return "redraft"
    return "guardrails"


async def redraft_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "redraft")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    text = fixes_text(state["critic"], state["issues"])
    redrafted = await _logged(
        ctx.session,
        ctx.run,
        AgentName.WRITER,
        lambda: write(spec, text, ctx.gateway),
        failed,
        lock=ctx.lock,
    )
    draft, issues = state["draft"], state["issues"]
    if redrafted is not None:
        draft = redrafted
        failed.pop(AgentName.WRITER.value, None)  # the second go worked: the first failure is moot
        issues = code_checks(spec, draft, ctx.config)
    return {"draft": draft, "issues": issues, "failed": failed}


async def guardrails_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "guardrails")
    spec = ctx.make_spec(state["research"])
    draft, issues, verdict = state["draft"], state["issues"], state["critic"]
    assert draft is not None

    def still_fails(sentence: str) -> bool:
        return bool(
            check_figures(sentence, spec.allowed)
            or blocked_words(sentence, ctx.config.extra_blocked_words)
            or (spec.pillar is not None and spec.pillar.fails(sentence))
        )

    final, removed = strip(draft, issues, still_fails)
    return {
        "draft": final,
        "guardrails": {
            "checks": [
                "every finding has evidence",
                "every figure equals a stored result",
                "no decision wording",
                "every citation resolves to a retrieved passage",
            ],
            "issues_after_critic": issues,
            "removed": removed,
            "critic_verdict": (verdict or {}).get("verdict", NOT_AVAILABLE),
            "critic_returned_draft": bool(verdict and verdict["verdict"] == "fix"),
        },
    }


async def finalize_node(state: GraphState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    ctx = runtime.context
    await _report(ctx, "finalize")
    async with ctx.lock:
        report_id = await ctx.finalize(state)
    return {"report_id": str(report_id)}


# --- the graph ---------------------------------------------------------------------------------


def build_graph(saver: PgCheckpointSaver) -> Any:
    graph = StateGraph(GraphState, context_schema=AgentContext)
    graph.add_node("research", research_node)
    graph.add_node("reuse_research", reuse_research_node)
    graph.add_node("plan", plan_node)
    graph.add_node("research_task", research_task_node, input_schema=TaskInput)
    graph.add_node("review", review_node)
    graph.add_node("merge", merge_node)
    graph.add_node("write", write_node)
    graph.add_node("critic", critic_node)
    graph.add_node("redraft", redraft_node)
    graph.add_node("guardrails", guardrails_node)
    graph.add_node("finalize", finalize_node)

    graph.add_conditional_edges(
        START,
        route_start,
        {"research": "research", "reuse_research": "reuse_research", "plan": "plan"},
    )
    graph.add_edge("research", "write")
    graph.add_edge("reuse_research", "write")
    graph.add_conditional_edges("plan", after_plan, ["research_task", "merge"])
    graph.add_edge("research_task", "review")
    graph.add_conditional_edges("review", after_review, ["research_task", "merge"])
    graph.add_edge("merge", "write")
    graph.add_conditional_edges("write", after_write, {"critic": "critic", "finalize": "finalize"})
    graph.add_conditional_edges(
        "critic", after_critic, {"redraft": "redraft", "guardrails": "guardrails"}
    )
    graph.add_edge("redraft", "guardrails")
    graph.add_edge("guardrails", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=saver)


async def unfinished_state(session: AsyncSession, run_id: uuid.UUID) -> GraphState | None:
    """The state a run's graph stopped in, if it stopped before its end; None if it has no
    checkpoint or finished."""
    graph = build_graph(PgCheckpointSaver(session))
    snapshot = await graph.aget_state({"configurable": {"thread_id": str(run_id)}})
    return snapshot.values if snapshot.next else None


async def run_graph(
    ctx: AgentContext,
    *,
    rerun: AgentName | None = None,
    previous: dict[str, dict[str, Any]] | None = None,
    resume: bool = False,
    commit: bool = False,
    fingerprints: dict[str, str] | None = None,
) -> GraphState:
    """Run the graph on the run's thread. ``resume`` carries on from the run's last checkpoint
    instead of starting a pass; it raises LookupError if the run has none. ``commit`` commits the
    session with each checkpoint, so finished steps survive a failure (loss mitigation)."""
    saver = PgCheckpointSaver(ctx.session, ctx.lock, commit=commit)
    graph = build_graph(saver)
    config: RunnableConfig = {
        "configurable": {"thread_id": str(ctx.run.id)},
        "max_concurrency": ctx.config.graph.research_concurrency,
        # For LangSmith (ignored while tracing is off): names and the case ID, never case text.
        # Not ``metadata``: the checkpoint saver stores it with each checkpoint, which changes how
        # a second pass on the same thread starts (tests/db/test_agent_graph.py).
        "run_name": f"agents.{ctx.run.feature}",
        "tags": ["mortgage", f"case:{ctx.run.case_id}"],
    }
    graph_input: GraphState | None
    if resume:
        if await saver.aget_tuple(config) is None:
            raise LookupError(f"run {ctx.run.id} has no checkpoint to resume from")
        graph_input = None
    else:
        graph_input = initial_state(
            rerun, previous or {}, agentic=ctx.agentic is not None, fingerprints=fingerprints
        )
    # "sync": each checkpoint is saved before the next step runs.
    final: GraphState = await graph.ainvoke(graph_input, config, context=ctx, durability="sync")
    return final
