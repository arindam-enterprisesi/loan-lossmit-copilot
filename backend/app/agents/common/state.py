"""The state and context every pillar's report graph shares.

``ReportState`` holds only plain data, so every checkpoint is plain data: each agent's output, the
checks and what failed. The database session, the config and everything else a step needs travel
in ``ReportContext`` (the graph's ``context_schema``), never in the state. Every pass starts from
a state of its own making (``initial_state``), so a re-run on the same thread never sees what an
earlier pass left.

Docs: docs.langchain.com/oss/python/langgraph/graph-api (state, context) and
docs.langchain.com/oss/python/langchain/runtime.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from itertools import count
from typing import Any, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.dossier import Dossier
from app.agents.common.draft import DraftSpec
from app.agents.config import AgentsConfig
from app.agents.tools.context import ToolContext
from app.db.enums import AgentName, AgentRunName
from app.db.models import AnalysisRun
from app.rag.store import RagStore

ProgressFn = Callable[[str, float], Awaitable[None]]
# What one agent's step returns: (output, call info), as ``logged`` records it.
AgentResult = tuple[dict[str, Any], dict[str, Any]]
# The Critic: (context, spec, draft, what the code checks found).
CriticWork = Callable[
    ["ReportContext", DraftSpec, "dict[str, Any]", "list[dict[str, str]]"], Awaitable[AgentResult]
]

# The stage each step reports, and how far through the run it leaves the job.
STAGES: dict[str, tuple[str, float]] = {
    "research": ("researching", 0.25),
    "write": ("writing", 0.45),
    "critic": ("checking", 0.6),
    "redraft": ("redrafting", 0.75),
    "guardrails": ("guardrails", 0.85),
    "finalize": ("report", 0.95),
}


class ReportState(TypedDict):
    rerun: str | None  # the agent a person asked to run again, or None for a whole run
    previous: dict[str, dict[str, Any]]  # the newest successful output of each agent, for a re-run
    research: dict[str, Any] | None  # the Researcher's report (code-checked)
    draft: dict[str, Any] | None  # the Writer's draft; after ``guardrails`` the final one
    issues: list[dict[str, str]]  # what the code checks found in the current draft
    critic: dict[str, Any] | None  # {"verdict", "fixes", "code_checks"}
    guardrails: dict[str, Any]
    failed: dict[str, str]  # agent (or sub-agent task) -> error class
    report_id: str | None
    # Loss mitigation: the stage fingerprints taken before the pass read its inputs, so the report
    # is recorded against what it was written from, even when it finishes in a later job.
    fingerprints: dict[str, str]


def initial_state(
    rerun: AgentName | None,
    previous: dict[str, dict[str, Any]],
    *,
    fingerprints: dict[str, str] | None = None,
) -> ReportState:
    return {
        "rerun": rerun.value if rerun else None,
        "previous": previous,
        "research": None,
        "draft": None,
        "issues": [],
        "critic": None,
        "guardrails": {},
        "failed": {},
        "report_id": None,
        "fingerprints": fingerprints or {},
    }


@dataclass
class ReportContext:
    """What a step needs that is not plain data. Never stored in a checkpoint."""

    session: AsyncSession
    run: AnalysisRun
    config: AgentsConfig
    store: RagStore
    # The Writer's and Critic's spec, from the research output (it carries the checks to run).
    make_spec: Callable[[dict[str, Any] | None], DraftSpec]
    # Writes the report from the final state and returns its ID.
    finalize: Callable[[ReportState], Awaitable[uuid.UUID]]
    # The pillar's Critic (an agent with the tools the pillar gives it).
    critic: CriticWork
    dossier: Dossier | None = None
    progress: ProgressFn | None = None
    # Taken around every use of ``session``: sub-agents run side by side and a session cannot.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    progress_floor: float = 0.0  # progress never goes back, even when a round of research repeats
    scenario_numbers: Iterator[int] = field(default_factory=lambda: count(1))  # what-if refs

    def tool_context(self, agent: AgentRunName, **changes: Any) -> ToolContext:
        """A tool context of this agent's own: what one agent retrieved is not another's to cite."""
        values: dict[str, Any] = {
            "session": self.session,
            "case_id": self.run.case_id,
            "config": self.config,
            "store": self.store,
            "dossier": self.dossier,
            "lock": self.lock,
            "scenario_numbers": self.scenario_numbers,
            "run": self.run,
            "agent": agent,
        }
        values.update(changes)
        return ToolContext(**values)
