"""A sub-agent under model routing: run it on the light tier, check what came back, and run it once
more on the standard tier if the check says so (docs/model-routing-plan.md).

Each try is its own row in the run log. The second try has a context of its own, so nothing the
first one retrieved or computed can be cited by it. A failure is reported only if nothing usable
came back from either try.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.logged import logged
from app.db.enums import AgentRunName
from app.db.models import AnalysisRun
from app.llm.routing import LIGHT, STANDARD, RedoReason, Tier, load_routing_config

C = TypeVar("C")


def redo_reason(output: dict[str, Any]) -> RedoReason | None:
    """Why this checked result should be tried again, or None. Code only: no model judges it."""
    for key in ("references", "scenarios"):
        if key in output and not output[key]:
            return "nothing_found"
    if output.get("removed"):
        return "removed_by_checks"
    if output.get("exhausted"):
        return "budget_spent"
    return None


async def run_routed(
    session: AsyncSession,
    run: AnalysisRun,
    agent: AgentRunName,
    *,
    routing: bool,
    context: Callable[[Tier | None], C],
    work: Callable[[C], Awaitable[tuple[dict[str, Any], dict[str, Any]]]],
    failed: dict[str, str],
    label: str,
    lock: asyncio.Lock | None = None,
) -> dict[str, Any] | None:
    """``logged`` for a sub-agent. ``context`` builds a fresh context on a tier. With routing off,
    or for a task routing.yaml does not list, this is one run on the task's own model."""
    settings = load_routing_config().subagents
    if not routing or agent.value not in settings.tasks:
        own = context(None)
        return await logged(session, run, agent, lambda: work(own), failed, label=label, lock=lock)

    reason: RedoReason | None = None

    async def first_try() -> tuple[dict[str, Any], dict[str, Any]]:
        nonlocal reason
        output, info = await work(context(LIGHT))
        found = redo_reason(output)
        reason = found if found in settings.redo_on else None
        marked = {**output, "tier": LIGHT}
        return ({**marked, "redo_reason": reason} if reason else marked), info

    first_failure: dict[str, str] = {}
    first = await logged(session, run, agent, first_try, first_failure, label=label, lock=lock)
    if first is None and "error" in settings.redo_on:
        reason = "error"
    if reason is None:
        failed.update(first_failure)
        return first

    async def second_try() -> tuple[dict[str, Any], dict[str, Any]]:
        output, info = await work(context(STANDARD))
        return {**output, "tier": STANDARD, "redo_of": reason}, info

    second_failure: dict[str, str] = {}
    second = await logged(session, run, agent, second_try, second_failure, label=label, lock=lock)
    if second is not None:
        return second
    if first is None:
        failed.update(second_failure)
    return first
