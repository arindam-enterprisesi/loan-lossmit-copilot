"""The personal loan graph (docs.langchain.com/oss/python/langgraph/graph-api):

    START -> research -> write -+-> critic -+-> redraft -> guardrails -> finalize
                                |           +------------> guardrails -> finalize
                                +---------------------------------------> finalize

``research`` is the Supervisor with its sub-agent tools (``supervisor.py``); the steps after it
are the ones every report shares (``add_report_steps``). The copilot always plans its research:
there is no fixed-questions path for personal loans.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import START, StateGraph

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.common.nodes import add_report_steps
from app.agents.common.state import ReportContext, ReportState
from app.agents.personal_banking.case import PlCase
from app.agents.personal_banking.supervisor import make_research_node


def build_graph(case: PlCase, saver: PgCheckpointSaver) -> Any:
    graph = StateGraph(ReportState, context_schema=ReportContext)
    graph.add_node("research", make_research_node(case))
    graph.add_edge(START, "research")
    graph.add_edge("research", "write")
    add_report_steps(graph)
    return graph.compile(checkpointer=saver)
