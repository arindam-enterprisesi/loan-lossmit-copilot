"""What a tool is, and how one is run safely (Feature Design 6.5: agents use only their own tools).

A tool is a typed, read-only function of the case: it validates its arguments, reads stored results
or the guideline index, and returns text for the model plus the same thing as plain data, the
evidence it came from, and the figures it computed. It never decides anything and never changes
anything. ``execute`` is the one way to run a tool, and it never raises: a bad call, an unknown
tool or a failure comes back to the model as an error result it can read and correct, so one bad
tool call cannot stop a run.

Everything a tool returns as text has gone through ``clean_text`` (document and guideline text is
data, never instructions) and is cut to the result budget in ``config/agents.yaml``.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import count
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig
from app.agents.context import fit
from app.agents.dossier import Dossier
from app.llm.types import ToolCall, ToolResult, ToolSpec
from app.rag.store import RagStore

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """A tool could not do what was asked, for a reason the model may read and act on.

    The message goes back to the model as the tool's result, so it names what is wrong (never
    document text) and, where it can, what to ask for instead."""


@dataclass(frozen=True)
class ToolOutput:
    text: str  # what the model reads (cleaned; ``execute`` cuts it to the budget)
    data: dict[str, Any] = field(default_factory=dict)  # the same as plain data, with workings
    summary: str = ""  # one line for the audit trail: IDs and figures, never document text
    evidence_refs: tuple[str, ...] = ()  # passage, calculation or rule IDs it came from
    numbers: frozenset[Decimal] = frozenset()  # figures it computed: they may be cited later


@dataclass
class ToolContext:
    """What a tool may use. One per agent run, so what one agent saw is not another's."""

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


ToolFn = Callable[[ToolContext, Any], Awaitable[ToolOutput]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    run: ToolFn
    # What the audit trail keeps of the arguments. Default: all of them. A tool whose arguments
    # can carry text from the case keeps only a harmless description of them instead.
    audit_args: Callable[[Any], dict[str, Any]] | None = None

    def spec(self) -> ToolSpec:
        return ToolSpec.from_model(self.name, self.description, self.args_model)

    def audit(self, args: BaseModel) -> dict[str, Any]:
        return self.audit_args(args) if self.audit_args else args.model_dump(mode="json")


@dataclass(frozen=True)
class Executed:
    """One tool call, as it ran."""

    call: ToolCall
    result: ToolResult  # what goes back to the model
    output: ToolOutput | None  # None when the call failed
    error: str | None
    duration_ms: int
    arguments: dict[str, Any]  # what the audit trail keeps


def _problems(exc: ValidationError) -> str:
    # Field names and reasons only: never echo the value back.
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    )


async def execute(tools: Mapping[str, Tool], ctx: ToolContext, call: ToolCall) -> Executed:
    """Run one call. Never raises: a failure is an error result for the model to read."""
    started = time.perf_counter()

    def failed(message: str, arguments: dict[str, Any] | None = None) -> Executed:
        return Executed(
            call=call,
            result=ToolResult(call.id, message, is_error=True),
            output=None,
            error=message,
            duration_ms=round((time.perf_counter() - started) * 1000),
            arguments=arguments if arguments is not None else {},
        )

    tool = tools.get(call.name)
    if tool is None:
        return failed(f"unknown tool {call.name!r}; the tools are: {', '.join(tools)}")
    try:
        args = tool.args_model.model_validate(call.arguments)
    except ValidationError as exc:
        return failed(f"invalid arguments: {_problems(exc)}")
    arguments = tool.audit(args)
    try:
        output = await tool.run(ctx, args)
    except ToolError as exc:
        return failed(str(exc), arguments)
    except Exception as exc:
        # The class only: a message can carry text from the case.
        logger.warning("tool %s failed case=%s: %s", tool.name, ctx.case_id, type(exc).__name__)
        return failed(f"the tool failed ({type(exc).__name__})", arguments)
    ctx.computed_numbers |= output.numbers
    return Executed(
        call=call,
        result=ToolResult(call.id, fit(output.text, ctx.config.tools.max_result_chars)),
        output=output,
        error=None,
        duration_ms=round((time.perf_counter() - started) * 1000),
        arguments=arguments,
    )
