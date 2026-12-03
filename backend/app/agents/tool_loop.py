"""The tool loop: the model asks for tools, code runs them, the model reads the results, until it
answers in text or its step budget is spent.

``Gateway.step`` gives one turn; this module owns what the gateway leaves to the caller (see
``docs/architecture.md``): the step budget, a repeated call, too many calls in one turn, unknown
tools and bad arguments (each answered with an error result the model can read and correct), and
the audit callback for every call that ran. The schema-checked answer is a separate gateway call
the agent makes afterwards, reading what the tools returned (``render_tool_results``).

``require_tool`` names a tool the agent's answer depends on: an agent that stops without having
asked for it is reminded once (``reminder`` replaces some prompt variables), within the budget.

A model that fails raises ``GatewayError`` to the caller, which records the agent as failed
(``_logged``); a tool that fails never stops the loop, and neither does a failing audit write.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.base import Executed, Tool, ToolContext, execute
from app.db.enums import AgentRunName
from app.db.models import AnalysisRun
from app.llm.gateway import Gateway
from app.llm.types import Message, ToolCall, ToolResult
from app.services import report_writer

logger = logging.getLogger(__name__)

RecordFn = Callable[[Executed], Awaitable[None]]


@dataclass
class ToolLoopResult:
    text: str  # the model's last words: its answer if it stopped asking for tools
    steps: int  # model turns taken
    executed: list[Executed] = field(default_factory=list)
    exhausted: bool = False  # the step budget ran out while the model was still asking for tools
    history: list[Message] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = ""
    model: str = ""


def tool_call_recorder(
    session: AsyncSession,
    run: AnalysisRun,
    agent: AgentRunName,
    scope: str | None = None,
    lock: asyncio.Lock | None = None,
) -> RecordFn:
    """Write each tool call to the audit trail (``agent_tool_calls``) as it finishes. ``lock`` is
    the one agents running side by side share around the session."""
    guard = lock or contextlib.nullcontext()

    async def record(done: Executed) -> None:
        output = done.output
        async with guard:
            await report_writer.record_tool_call(
                session,
                run,
                agent,
                done.call.name,
                scope=scope,
                arguments=done.arguments,
                result_summary=output.summary if output else None,
                evidence_refs=list(output.evidence_refs) if output else [],
                error=done.error,
                duration_ms=done.duration_ms,
            )

    return record


def _key(call: ToolCall) -> str:
    return f"{call.name}:{json.dumps(call.arguments, sort_keys=True, default=str)}"


async def run_tool_loop(
    *,
    gateway: Gateway,
    task: str,
    prompt_id: str,
    variables: dict[str, Any],
    tools: Mapping[str, Tool],
    ctx: ToolContext,
    max_steps: int,
    record: RecordFn | None = None,
    provider: str | None = None,
    require_tool: str | None = None,
    reminder: Mapping[str, Any] | None = None,
) -> ToolLoopResult:
    if max_steps < 1:
        raise ValueError("a tool loop needs at least one step")
    specs = [tool.spec() for tool in tools.values()]
    per_turn = ctx.config.tools.max_calls_per_step
    result = ToolLoopResult(text="", steps=0)
    asked: set[str] = set()
    history: list[Message] = []
    reminded = False
    for step in range(1, max_steps + 1):
        turn = await gateway.step(
            task, prompt_id, variables, specs, history=history, provider=provider
        )
        result.steps = step
        result.text = turn.text
        result.input_tokens += turn.input_tokens
        result.output_tokens += turn.output_tokens
        result.provider, result.model = turn.provider, turn.model
        if not turn.tool_calls:
            missing = require_tool is not None and all(
                done.call.name != require_tool for done in result.executed
            )
            if missing and not reminded and step < max_steps:
                reminded = True
                variables = {**variables, **(reminder or {})}
                continue
            result.history = history
            return result
        answers: list[ToolResult] = []
        for index, call in enumerate(turn.tool_calls):
            if index >= per_turn:
                answers.append(
                    ToolResult(
                        call.id,
                        f"too many tool calls in one turn (at most {per_turn}); ask for this "
                        "again in your next turn",
                        is_error=True,
                    )
                )
                continue
            if _key(call) in asked:
                answers.append(
                    ToolResult(
                        call.id,
                        "you already asked for exactly this; use the earlier result",
                        is_error=True,
                    )
                )
                continue
            asked.add(_key(call))
            done = await execute(tools, ctx, call)
            result.executed.append(done)
            if record is not None:
                try:
                    await record(done)
                except Exception as exc:  # the audit must never stop the run
                    logger.warning("tool call not recorded: %s", type(exc).__name__)
            answers.append(done.result)
        history = turn.extend(history, answers)
    result.history = history
    result.exhausted = True
    return result
