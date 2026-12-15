"""The agents' tools, as ``@tool`` functions (docs.langchain.com/oss/python/langchain/tools).

One concern per file: guidelines (search_passages, get_passage), what_if (what_if, rules_what_if),
evidence (lookup_evidence, check_wording) and lm (the loss mitigation reads and the option claims
check). A pillar agent imports the tools it needs by name and passes them to ``create_agent``
(Feature Design 6.5: each agent has its own tools, and the Writer has none). ``ALL_TOOLS`` lists
every one, for tests and docs.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool

from app.agents.tools.context import ToolContext
from app.agents.tools.evidence import check_wording, lookup_evidence
from app.agents.tools.guidelines import get_passage, search_passages
from app.agents.tools.lm import (
    check_option_claims,
    get_case_facts,
    get_hardship_profile,
    get_waterfall_option,
)
from app.agents.tools.output import ToolError, ToolOutput
from app.agents.tools.what_if import rules_what_if, what_if

ALL_TOOLS: list[BaseTool] = [
    search_passages,
    get_passage,
    what_if,
    lookup_evidence,
    check_wording,
    get_waterfall_option,
    get_hardship_profile,
    get_case_facts,
    rules_what_if,
    check_option_claims,
]

__all__ = [
    "ALL_TOOLS",
    "ToolContext",
    "ToolError",
    "ToolOutput",
    "check_option_claims",
    "check_wording",
    "get_case_facts",
    "get_hardship_profile",
    "get_passage",
    "get_waterfall_option",
    "lookup_evidence",
    "rules_what_if",
    "search_passages",
    "what_if",
]
