"""The loss mitigation report graph (Feature Design 6.5 and 8.5):

    START -> research -> write -> critic -> ... -> finalize

``research`` is the Supervisor and its sub-agents (``supervisor.py``), or with ``graph.agentic_lm``
off the classic Researcher: the fixed questions put to the guideline assistant. A re-run of only the
Writer or the Critic reuses the stored Researcher's report. The steps from ``write`` on are the
shared ones (``app.agents.common.nodes``). The rules ran before this graph; it only explains them.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.common.logged import logged
from app.agents.common.nodes import add_report_steps, report
from app.agents.common.state import ReportState
from app.agents.loss_mitigation.state import LmContext
from app.agents.loss_mitigation.supervisor import supervised_research
from app.db.enums import AgentName


async def research_node(state: ReportState, runtime: Runtime[LmContext]) -> dict[str, Any]:
    ctx = runtime.context
    await report(ctx, "research")
    previous = state["previous"]
    if state["rerun"] not in (None, AgentName.RESEARCHER.value) and "researcher" in previous:
        return {"research": previous["researcher"]}  # a re-run of the Writer or the Critic
    failed = dict(state["failed"])
    if ctx.config.graph.agentic_lm:
        research = await supervised_research(ctx, failed)
    else:
        research = await logged(
            ctx.session, ctx.run, AgentName.RESEARCHER, ctx.classic, failed, lock=ctx.lock
        )
    return {"research": research, "failed": failed}


def build_graph(saver: PgCheckpointSaver) -> Any:
    graph = StateGraph(ReportState, context_schema=LmContext)
    graph.add_node("research", research_node)
    graph.add_edge(START, "research")
    graph.add_edge("research", "write")
    add_report_steps(graph)
    return graph.compile(checkpointer=saver)
