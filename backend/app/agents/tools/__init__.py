"""The agents' tools. ``TOOLS`` is every tool by name; ``tools_for`` picks the ones an agent may use
(Feature Design 6.5: each agent has its own tools, and the Writer has none)."""

from __future__ import annotations

from app.agents.tools.base import (
    Executed,
    Tool,
    ToolContext,
    ToolError,
    ToolOutput,
    execute,
)
from app.agents.tools.calculations import WHAT_IF
from app.agents.tools.claims import CHECK_OPTION_CLAIMS
from app.agents.tools.evidence import CHECK_WORDING, LOOKUP_EVIDENCE
from app.agents.tools.guidelines import GET_PASSAGE, SEARCH_PASSAGES
from app.agents.tools.lm import GET_CASE_FACTS, GET_HARDSHIP_PROFILE, GET_WATERFALL_OPTION
from app.agents.tools.what_if_rules import RULES_WHAT_IF

TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        SEARCH_PASSAGES,
        GET_PASSAGE,
        WHAT_IF,
        LOOKUP_EVIDENCE,
        CHECK_WORDING,
        GET_WATERFALL_OPTION,
        GET_HARDSHIP_PROFILE,
        GET_CASE_FACTS,
        RULES_WHAT_IF,
        CHECK_OPTION_CLAIMS,
    )
}


def tools_for(*names: str) -> dict[str, Tool]:
    """The named tools, in the order given. An agent is never handed a tool it was not named for."""
    missing = [n for n in names if n not in TOOLS]
    if missing:
        raise KeyError(f"no tool named {', '.join(map(repr, missing))}")
    return {name: TOOLS[name] for name in names}


__all__ = [
    "TOOLS",
    "Executed",
    "Tool",
    "ToolContext",
    "ToolError",
    "ToolOutput",
    "execute",
    "tools_for",
]
