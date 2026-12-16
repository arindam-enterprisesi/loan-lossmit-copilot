"""The steps every report graph shares, after its own research:

    write -+-> critic -+-> redraft -> guardrails -> finalize
           |           +------------> guardrails -> finalize
           +---------------------------------------> finalize     (no draft: nothing to check)

A pillar's ``graph.py`` adds its research node(s), connects them to ``"write"`` and calls
``add_report_steps(graph)`` (docs.langchain.com/oss/python/langgraph/graph-api).

The Critic sends the draft back at most once, and the code checks are never overruled. A step that
fails inside an agent does not stop the graph: ``logged`` records the failure and the report
completes with that part marked "not available" (Feature Design 6.5). ``guardrails`` and
``finalize`` are code.
"""

from __future__ import annotations

import logging
from typing import Any

from langgraph.graph import END, StateGraph
from langgraph.runtime import Runtime

from app.agents.common.draft import code_checks, fixes_text
from app.agents.common.guardrails import blocked_words, strip
from app.agents.common.logged import NOT_AVAILABLE, logged
from app.agents.common.state import STAGES, ReportContext, ReportState
from app.agents.common.writer import write_work
from app.db.enums import AgentName
from app.llm.checks import check_figures

logger = logging.getLogger(__name__)


async def report(ctx: ReportContext, step: str) -> None:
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


async def write_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "write")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    previous = state["previous"]
    draft = previous.get("writer")
    run_writer = state["rerun"] != AgentName.CRITIC.value or "writer" not in previous
    if run_writer or draft is None:
        draft = await logged(
            ctx.session,
            ctx.run,
            AgentName.WRITER,
            lambda: write_work(ctx, spec, "(none)"),
            failed,
            lock=ctx.lock,
        )
    return {"draft": draft, "failed": failed}


def after_write(state: ReportState) -> str:
    """No draft means nothing to check: the report is written without that part."""
    return "finalize" if state["draft"] is None else "critic"


async def critic_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "critic")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    first = state["draft"]
    assert first is not None  # ``after_write`` sends a missing draft straight to finalize
    issues = code_checks(spec, first, ctx.config)
    verdict = await logged(
        ctx.session,
        ctx.run,
        AgentName.CRITIC,
        lambda: ctx.critic(ctx, spec, first, issues),
        failed,
        lock=ctx.lock,
    )
    return {"issues": issues, "critic": verdict, "failed": failed}


def after_critic(state: ReportState) -> str:
    """Back to the Writer once if the Critic returned fixes, or if the Critic could not run but
    the code checks found something. Otherwise on to the guardrails."""
    verdict = state["critic"]
    if (verdict and verdict["verdict"] == "fix") or (verdict is None and state["issues"]):
        return "redraft"
    return "guardrails"


async def redraft_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "redraft")
    spec = ctx.make_spec(state["research"])
    failed = dict(state["failed"])
    text = fixes_text(state["critic"], state["issues"])
    redrafted = await logged(
        ctx.session,
        ctx.run,
        AgentName.WRITER,
        lambda: write_work(ctx, spec, text),
        failed,
        lock=ctx.lock,
    )
    draft, issues = state["draft"], state["issues"]
    if redrafted is not None:
        draft = redrafted
        failed.pop(AgentName.WRITER.value, None)  # the second go worked: the first failure is moot
        issues = code_checks(spec, draft, ctx.config)
    return {"draft": draft, "issues": issues, "failed": failed}


async def guardrails_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "guardrails")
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


async def finalize_node(state: ReportState, runtime: Runtime[ReportContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "finalize")
    async with ctx.lock:
        report_id = await ctx.finalize(state)
    return {"report_id": str(report_id)}


def add_report_steps(graph: StateGraph[Any, Any, Any, Any]) -> None:
    """Add ``write`` to ``finalize`` and their edges. The pillar connects its research to it."""
    graph.add_node("write", write_node)
    graph.add_node("critic", critic_node)
    graph.add_node("redraft", redraft_node)
    graph.add_node("guardrails", guardrails_node)
    graph.add_node("finalize", finalize_node)
    graph.add_conditional_edges("write", after_write, {"critic": "critic", "finalize": "finalize"})
    graph.add_conditional_edges(
        "critic", after_critic, {"redraft": "redraft", "guardrails": "guardrails"}
    )
    graph.add_edge("redraft", "guardrails")
    graph.add_edge("guardrails", "finalize")
    graph.add_edge("finalize", END)
