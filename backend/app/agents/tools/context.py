"""The context every agent runs with (``create_agent(..., context_schema=ToolContext)``).

Tools read it as ``runtime.context`` (``ToolRuntime[ToolContext]``) and the middleware reads it
the same way. It holds what must never go into graph state or a checkpoint: the database session,
the config, the retrieval store. One per agent run, so what one agent retrieved is not
another's to cite.
Docs: docs.langchain.com/oss/python/langchain/runtime
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import count
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.dossier import Dossier
from app.agents.config import AgentsConfig
from app.db.enums import AgentRunName
from app.db.models import AnalysisRun
from app.llm.routing import Tier, routing_enabled
from app.rag.store import RagStore


@dataclass
class Usage:
    """What the model calls of one agent run used; the middleware adds to it after each call."""

    input_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    provider: str = ""
    model: str = ""
    exhausted: bool = False  # the step budget ran out while the model was still asking for tools


@dataclass
class ToolContext:
    session: AsyncSession
    case_id: uuid.UUID
    config: AgentsConfig
    store: RagStore
    dossier: Dossier | None = None
    # The source sets (``rag.sources.SOURCE_SETS``) the agent may search and open; None means any.
    sources: frozenset[str] | None = None
    allowed_numbers: set[Decimal] = field(default_factory=set)  # the stored figures
    # Passage IDs a tool returned this run: the only ones the agent may cite (rule 2).
    retrieved: set[str] = field(default_factory=set)
    # Figures tools computed this run (what-if): they may be cited beside the stored ones.
    computed_numbers: set[Decimal] = field(default_factory=set)
    # Numbers the what-if scenarios. Agents of one run share it, so refs never collide.
    scenario_numbers: Iterator[int] = field(default_factory=lambda: count(1))
    # Taken around every use of ``session``: agents may run side by side, a session cannot.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Who is running, for the audit trail and the run log (middleware reads these).
    run: AnalysisRun | None = None
    agent: AgentRunName | None = None
    scope: str | None = None  # the findings or items this task covers
    prompt_id: str = ""
    # Model routing: whether it is on for this run, and the tier this agent runs on.
    routing: bool = field(default_factory=routing_enabled)
    tier: Tier | None = None
    usage: Usage = field(default_factory=Usage)
    # What the supervisor's sub-agent tools produced (each already checked by code), in call order.
    # Code merges them into the Researcher's report once the supervisor has finished.
    task_results: list[dict[str, Any]] = field(default_factory=list)
