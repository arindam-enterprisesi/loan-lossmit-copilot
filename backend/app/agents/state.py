"""The agent graph's state and context (see ``app.agents.graph``).

``GraphState`` holds only plain data, so every checkpoint is plain data: each agent's output, the
checks, what failed and the research plan and results. The database session, the gateway and
everything else a step needs travel in ``AgentContext``, never in the state.

``task_results`` is the one key with a reducer: the research sub-agents run side by side and each
adds its result. Every pass starts it with ``RESET`` so a re-run on the same thread never sees what
an earlier pass left there.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import count
from typing import Annotated, Any, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig
from app.agents.context import Note
from app.agents.dossier import Dossier
from app.agents.findings import CodedFinding
from app.agents.workflow import DraftSpec
from app.db.enums import AgentName
from app.db.models import AnalysisRun
from app.llm.gateway import Gateway
from app.rag.store import RagStore

ProgressFn = Callable[[str, float], Awaitable[None]]

RESET: dict[str, Any] = {"reset": True}


def collect(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add each sub-agent's result; a list that starts with ``RESET`` starts the results afresh."""
    if new and new[0].get("reset") is True:
        return list(new[1:])
    return [*old, *new]


class GraphState(TypedDict):
    rerun: str | None  # the agent a person asked to run again, or None for a whole run
    agentic: bool  # the Supervisor and sub-agents plan the research (else the fixed questions)
    previous: dict[str, dict[str, Any]]  # the newest successful output of each agent, for a re-run
    plan: list[dict[str, Any]]  # the research tasks of the round now running
    plan_source: str | None  # "supervisor", or "default" when the fixed questions were used
    round: int  # research rounds planned so far
    follow_up: list[dict[str, Any]]  # the tasks the Supervisor added after round one
    task_results: Annotated[list[dict[str, Any]], collect]  # every sub-agent's result
    research: dict[str, Any] | None  # the merged research report
    draft: dict[str, Any] | None  # the Writer's draft; after ``guardrails`` the final one
    issues: list[dict[str, str]]  # what the code checks found in the current draft
    critic: dict[str, Any] | None  # {"verdict", "fixes", "code_checks"}
    guardrails: dict[str, Any]
    failed: dict[str, str]  # agent (or sub-agent task) -> error class
    report_id: str | None
    # Loss mitigation: the stage fingerprints taken before the pass read its inputs, so the report
    # is recorded against what it was written from, even when it finishes in a later job.
    fingerprints: dict[str, str]


# What one agent's step returns: (output, call info), as ``workflow._logged`` records it.
AgentResult = tuple[dict[str, Any], dict[str, Any]]
# The Supervisor: (context, round, working notes, the only items a follow-up may cover).
Planner = Callable[["AgentContext", int, str, "set[str] | None"], Awaitable[AgentResult]]
# A research sub-agent: (context, task).
Worker = Callable[["AgentContext", "dict[str, Any]"], Awaitable[AgentResult]]
# The tool-using Critic: (context, spec, draft, what the code checks found).
CriticWork = Callable[
    ["AgentContext", DraftSpec, "dict[str, Any]", "list[dict[str, str]]"], Awaitable[AgentResult]
]
Results = Sequence[dict[str, Any]]


@dataclass(frozen=True)
class AgenticSetup:
    """What the Supervisor and the sub-agents work from, supplied by the pillar, so the graph
    knows nothing about either one's agents."""

    dossier: Dossier
    store: RagStore
    default_tasks: list[dict[str, Any]]  # the fixed tasks, when the Supervisor cannot plan
    planner: Planner
    workers: Mapping[str, Worker]  # by the agent a task names
    gaps: Callable[[Results], list[str]]  # code: what a follow-up could still look for
    notes: Callable[[Results, Sequence[str]], list[Note]]  # what the follow-up reads
    merge: Callable[[Results, RagStore], dict[str, Any]]  # code: the Researcher's report
    critic: CriticWork
    findings: list[CodedFinding] = field(
        default_factory=list
    )  # underwriting's research is by these
    allowed_numbers: frozenset[Decimal] | None = None  # None: the dossier's
    task_limit: int | None = None  # tasks in one round; None: graph.max_research_tasks


@dataclass
class AgentContext:
    """What a step needs that is not plain data. Never stored in a checkpoint."""

    session: AsyncSession
    run: AnalysisRun
    config: AgentsConfig
    gateway: Gateway | None
    # The classic Researcher's work: (output, call info). Differs by pillar.
    research: Callable[[], Awaitable[tuple[dict[str, Any], dict[str, Any]]]]
    # The Writer's and Critic's spec, from the research output (it carries the checks to run).
    make_spec: Callable[[dict[str, Any] | None], DraftSpec]
    # Writes the report from the final state and returns its ID.
    finalize: Callable[[GraphState], Awaitable[uuid.UUID]]
    progress: ProgressFn | None = None
    agentic: AgenticSetup | None = None
    # Taken around every use of ``session``: sub-agents run side by side and a session cannot.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    scenario_numbers: Iterator[int] = field(default_factory=lambda: count(1))  # what-ifs
    progress_floor: float = 0.0  # progress never goes back, even when a round of research repeats


def initial_state(
    rerun: AgentName | None,
    previous: dict[str, dict[str, Any]],
    *,
    agentic: bool = False,
    fingerprints: dict[str, str] | None = None,
) -> GraphState:
    return {
        "rerun": rerun.value if rerun else None,
        "agentic": agentic,
        "previous": previous,
        "plan": [],
        "plan_source": None,
        "round": 0,
        "follow_up": [],
        "task_results": [RESET],
        "research": None,
        "draft": None,
        "issues": [],
        "critic": None,
        "guardrails": {},
        "failed": {},
        "report_id": None,
        "fingerprints": fingerprints or {},
    }
