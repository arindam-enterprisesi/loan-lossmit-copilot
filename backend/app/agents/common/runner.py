"""Run a pillar's report graph on a run's thread, with checkpoints (Feature Design 6.5).

    final = await run_report(build_graph, ctx, state)               # a pass
    final = await run_report(build_graph, ctx, None, resume=True)   # carry a stopped run on

After every step the graph saves a checkpoint in our own tables (``agent_checkpoints``, behind
tenant security; ``app.agents.checkpoint``). ``build_graph`` is the pillar's own
(``underwriting.graph.build_graph`` and so on). LangGraph is imported only in ``app.agents``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from langgraph.checkpoint.base import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.common.state import ReportContext, ReportState

BuildGraph = Callable[[PgCheckpointSaver], Any]


async def unfinished_state(
    build_graph: BuildGraph, session: AsyncSession, run_id: uuid.UUID
) -> ReportState | None:
    """The state a run's graph stopped in, if it stopped before its end; None if it has no
    checkpoint or finished."""
    graph = build_graph(PgCheckpointSaver(session))
    snapshot = await graph.aget_state({"configurable": {"thread_id": str(run_id)}})
    return snapshot.values if snapshot.next else None


async def run_report(
    build_graph: BuildGraph,
    ctx: ReportContext,
    state: ReportState | None,
    *,
    resume: bool = False,
    commit: bool = False,
    max_concurrency: int | None = None,
) -> ReportState:
    """Run the graph on the run's thread. ``resume`` carries on from the run's last checkpoint
    instead of starting a pass; it raises LookupError if the run has none. ``commit`` commits the
    session with each checkpoint, so finished steps survive a failure (loss mitigation)."""
    saver = PgCheckpointSaver(ctx.session, ctx.lock, commit=commit)
    graph = build_graph(saver)
    config: RunnableConfig = {
        "configurable": {"thread_id": str(ctx.run.id)},
        # For LangSmith (ignored while tracing is off): names and the case ID, never case text.
        # Not ``metadata``: the checkpoint saver stores it with each checkpoint, which changes how
        # a second pass on the same thread starts (tests/db/test_agent_graph.py).
        "run_name": f"agents.{ctx.run.feature}",
        "tags": ["mortgage", f"case:{ctx.run.case_id}"],
    }
    if max_concurrency is not None:
        config["max_concurrency"] = max_concurrency
    graph_input: ReportState | None
    if resume:
        if await saver.aget_tuple(config) is None:
            raise LookupError(f"run {ctx.run.id} has no checkpoint to resume from")
        graph_input = None
    else:
        graph_input = state
    # "sync": each checkpoint is saved before the next step runs.
    final: ReportState = await graph.ainvoke(graph_input, config, context=ctx, durability="sync")
    return final
