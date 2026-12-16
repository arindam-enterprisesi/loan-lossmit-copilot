"""What the loss mitigation graph and its Supervisor need beyond the shared report contract.

The graph's state is the shared ``ReportState`` (plain data). ``LmContext`` is the graph's context:
the shared ``ReportContext`` plus what is only loss mitigation's (the items code listed, the
passages the rules cite, the fixed-questions Researcher). ``LmToolContext`` is the context every
agent's tools get: the shared ``ToolContext`` plus the items, so a sub-agent tool can check its
arguments against them. Neither is ever stored in a checkpoint.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, fields
from decimal import Decimal
from typing import Any

from app.agents.common.state import AgentResult, ReportContext
from app.agents.loss_mitigation.case import LmCase
from app.agents.tools.context import ToolContext
from app.db.enums import AgentRunName


@dataclass(kw_only=True)
class LmToolContext(ToolContext):
    case: LmCase | None = None
    # The tasks the Supervisor's tools have accepted, as (agent, ask, change): one is only run once,
    # and their number is capped. Claimed before the task runs, so tools called side by side count.
    claimed: set[tuple[str, str, str | None]] = field(default_factory=set)
    task_limit: int = 1
    # How many sub-agents may run at once (``graph.research_concurrency``).
    slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))


@dataclass(kw_only=True)
class LmContext(ReportContext):
    case: LmCase
    rule_passages: list[str]  # the passages the reached options' conditions cite
    stored_numbers: frozenset[Decimal]  # the figures the agents may repeat
    # The classic Researcher (``graph.agentic_lm`` off): the fixed questions put to the guideline
    # assistant.
    classic: Callable[[], Awaitable[AgentResult]]

    def tool_context(self, agent: AgentRunName, **changes: Any) -> LmToolContext:
        values: dict[str, Any] = {"allowed_numbers": set(self.stored_numbers), **changes}
        base = super().tool_context(agent, **values)
        return LmToolContext(
            **{f.name: getattr(base, f.name) for f in fields(base)},
            case=self.case,
            task_limit=self.config.graph.max_lm_research_tasks,
            slots=asyncio.Semaphore(self.config.graph.research_concurrency),
        )
