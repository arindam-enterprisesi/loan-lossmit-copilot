"""The underwriting graph (Feature Design 6.5):

    START -> research -> write -+-> critic -+-> redraft -> guardrails -> finalize
                                |           +------------> guardrails -> finalize
                                +---------------------------------------> finalize

``research`` is the Supervisor and its sub-agents (``supervisor.py``), or the fixed questions when
``graph.agentic_underwriting`` is off. From ``write`` on, the steps are the ones every report
shares (``app.agents.common.nodes``). Each step saves a checkpoint, so a stopped run can carry on.

Docs: docs.langchain.com/oss/python/langgraph/graph-api.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import START, StateGraph

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.common.nodes import add_report_steps
from app.agents.common.state import ReportContext, ReportState
from app.agents.underwriting.supervisor import Classic, make_research_node


def build_graph(saver: PgCheckpointSaver, classic: Classic | None = None) -> Any:
    graph = StateGraph(ReportState, context_schema=ReportContext)
    graph.add_node("research", make_research_node(classic))
    graph.add_edge(START, "research")
    graph.add_edge("research", "write")
    add_report_steps(graph)
    return graph.compile(checkpointer=saver)
