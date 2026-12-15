"""The run log around one agent: ``logged`` runs it, records its attempt, and never lets it stop a
report. If an agent fails, the report still completes: its section says "not available" and the
run log shows the failure (Feature Design 6.5).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import AgentName, AgentRunName, AgentRunStatus
from app.db.models import AnalysisRun
from app.services.report_writer import record_agent_run

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "not available"


async def logged(
    session: AsyncSession,
    run: AnalysisRun,
    agent: AgentName | AgentRunName,
    work: Callable[[], Awaitable[tuple[dict[str, Any], dict[str, Any]]]],
    failed: dict[str, str],
    *,
    label: str | None = None,
    lock: asyncio.Lock | None = None,
) -> dict[str, Any] | None:
    """Run one agent and add its attempt to the run log. ``work`` returns (output, call info).

    A failure is recorded in ``failed`` (under ``label``, default the agent's name, to tell apart
    several tasks of one sub-agent) and in the run log, and the result is None: the report
    completes without that agent's part. ``lock`` is taken around the session use only, never
    around ``work``, so agents running side by side wait only for each other's database writes."""
    started = datetime.now(UTC)
    guard = lock or contextlib.nullcontext()
    try:
        output, info = await work()
    except Exception as exc:
        logger.warning("agent %s failed run=%s: %s", agent.value, run.id, type(exc).__name__)
        failed[label or agent.value] = type(exc).__name__
        async with guard:
            await record_agent_run(
                session,
                run,
                agent,
                status=AgentRunStatus.FAILED,
                error=f"{agent.value} did not complete ({type(exc).__name__})",
                started_at=started,
                finished_at=datetime.now(UTC),
            )
        return None
    async with guard:
        await record_agent_run(
            session,
            run,
            agent,
            status=AgentRunStatus.SUCCEEDED,
            provider=info.get("provider"),
            model=info.get("model"),
            prompt_id=info.get("prompt_id"),
            output=output,
            input_tokens=info.get("input_tokens"),
            output_tokens=info.get("output_tokens"),
            skills=info.get("skills"),
            started_at=started,
            finished_at=datetime.now(UTC),
        )
    return output


def call_info(call: Any) -> dict[str, Any]:
    """What the run log keeps of a gateway call: who answered, which prompt, what it used."""
    return {
        "provider": call.provider,
        "model": call.model,
        "prompt_id": call.prompt_id,
        "input_tokens": call.input_tokens,
        "output_tokens": call.output_tokens,
    }
