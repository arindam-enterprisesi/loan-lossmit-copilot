"""Middleware for every agent: what the gateway did around a model call, for ``create_agent``.

An agent is ``create_agent(model, tools, ..., middleware=agent_middleware(...))``
(docs.langchain.com/oss/python/langchain/middleware). Three small middleware objects do the work:

* ``ModelCalls`` wraps each model call: a JSON call log, the token tally, errors that carry a class
  name and a status but never provider text, a reply cut off or refused is an error, a step budget
  that ends the run cleanly, and one re-ask when the structured answer does not validate.
* ``StepLimits`` runs after each model turn: no more turns once the budget is spent, and the
  ``require_tool`` reminder (once).
* ``ToolCalls`` wraps each tool call: a call over the per-turn cap or asked twice is answered with
  an error the model can read, a tool that fails never stops the run, nothing echoes the arguments,
  the result is cleaned and cut, and the call goes to the audit trail.

Nothing here keeps state on the middleware objects (parallel tool calls and sub-agents would race on
it). Counters live on ``ToolContext.usage``; limits are worked out from the messages of the run.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
    hook_config,
)
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphBubbleUp
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import BaseModel, ValidationError

from app.agents.common.context import fit
from app.agents.tools.context import ToolContext, Usage
from app.agents.tools.output import ToolError
from app.llm.adapters.langchain import _REFUSED_REASONS, _TRUNCATED_REASONS
from app.llm.tasks import clean_text
from app.services import report_writer

logger = logging.getLogger(__name__)
call_log = logging.getLogger("app.llm.calls")  # the gateway's log, same shape

# Stop reasons beyond the ones the gateway adapters know: Anthropic ends a refused reply with
# "refusal", Bedrock Converse with "content_filtered" or "guardrail_intervened".
TRUNCATED = frozenset(_TRUNCATED_REASONS)
REFUSED = frozenset(_REFUSED_REASONS | {"refusal", "content_filtered", "guardrail_intervened"})
_STOP_KEYS = ("stop_reason", "finish_reason", "stopReason")

RETRY_INSTRUCTION = (
    "Your previous reply did not match the required output schema.\n"
    "Validation error:\n{error}\n"
    "Reply again with only output that matches the schema exactly."
)
ANSWER_NOW = (
    "The tool budget is spent. Answer now, in the required format, using only what the tools "
    "returned above. Do not ask for more tools."
)
OVER_CAP = "too many tool calls in one turn (at most {cap}); ask for this again in your next turn"
REPEATED = "you already asked for exactly this; use the earlier result"
DEFAULT_REMINDER = "You have not called {tool} yet. Call it now."


class AgentModelError(Exception):
    """A model call could not give a usable reply.

    ``reason`` is a class name and an HTTP status, or one of our own sentences: never the provider's
    message, which can quote what we sent (the case)."""

    def __init__(self, task: str, reason: str, prompt_id: str = "") -> None:
        label = f"{task} / {prompt_id}" if prompt_id else task
        super().__init__(f"[{label}] {reason}")
        self.task = task
        self.prompt_id = prompt_id
        self.reason = reason


# --- helpers -----------------------------------------------------------------------------------


def _context(runtime: Any) -> ToolContext:
    ctx = getattr(runtime, "context", None)
    if not isinstance(ctx, ToolContext):
        raise TypeError("an agent must run with a ToolContext (create_agent context_schema)")
    return ctx


def _messages(state: Any) -> list[AnyMessage]:
    return list(state["messages"])


def _status(exc: BaseException) -> int | None:
    """The HTTP status a provider error carries, wherever the SDK keeps it."""
    for holder in (exc, getattr(exc, "response", None)):
        if holder is None:
            continue
        value = getattr(holder, "status_code", None)
        if isinstance(holder, dict):  # botocore ClientError.response
            value = holder.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def _reason(exc: BaseException) -> str:
    status = _status(exc)
    return type(exc).__name__ + (f" (HTTP {status})" if status else "")


def _stop_reason(message: BaseMessage) -> str:
    metadata = getattr(message, "response_metadata", None) or {}
    for key in _STOP_KEYS:
        if metadata.get(key):
            return str(metadata[key])
    return ""


def _refused(message: BaseMessage) -> bool:
    kwargs = getattr(message, "additional_kwargs", None) or {}
    return bool(kwargs.get("refusal")) or _stop_reason(message) in REFUSED


def _fields_only(exc: BaseException) -> str:
    """Where an answer failed validation and why: never the values."""
    problem: BaseException | None = exc
    while problem is not None and not isinstance(problem, ValidationError):
        problem = problem.__cause__ or getattr(problem, "source", None)
    if isinstance(problem, ValidationError):
        return "\n".join(
            f"- {'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in problem.errors(include_input=False, include_url=False)
        )
    return "- the reply was not valid JSON for the required format"


def identify(model: Any) -> tuple[str, str]:
    """(provider, model id) of a chat model, for the run log."""
    try:
        params = model._get_ls_params()
    except Exception:
        params = {}
    provider = str(params.get("ls_provider") or type(model).__name__)
    name = params.get("ls_model_name") or getattr(model, "model_name", None) or ""
    return provider, str(name)


def _last_ai(messages: Sequence[BaseMessage]) -> AIMessage | None:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            return message
    return None


def _call_key(call: Any) -> str:
    return f"{call['name']}:{json.dumps(call['args'], sort_keys=True, default=str)}"


def _tool_refusal(messages: Sequence[BaseMessage], call_id: str, cap: int) -> str | None:
    """Why this call is not run, worked out from the messages alone: a call past the per-turn cap,
    or the same call (name and arguments) as one already accepted. ``None`` means run it."""
    asked: set[str] = set()
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for index, call in enumerate(message.tool_calls):
            mine = call["id"] == call_id
            if index >= cap:
                if mine:
                    return OVER_CAP.format(cap=cap)
                continue
            key = _call_key(call)
            if key in asked:
                if mine:
                    return REPEATED
                continue
            if mine:
                return None
            asked.add(key)
    return None


def _transcript(messages: Sequence[BaseMessage], limit: int) -> str:
    """What the tools returned so far, as one block of text (the budget-cut view the old second
    call read), so the last turn needs no tools bound."""
    asked: dict[str | None, str] = {}
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                args = ", ".join(
                    f"{k}={json.dumps(v, default=str)}" for k, v in call["args"].items()
                )
                asked[call["id"]] = clean_text(f"{call['name']}({args})")
    blocks = []
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        head = f"- {asked.get(message.tool_call_id, message.name or 'tool')}"
        body = [clean_text(line) for line in message.text.splitlines() if line.strip()]
        first, rest = (body[0], body[1:]) if body else ("(empty)", [])
        failed = " (failed)" if message.status == "error" else ""
        blocks.append("\n".join([f"{head}{failed} -> {first}", *(f"  {line}" for line in rest)]))
    return fit("\n".join(blocks) or "(no tool calls)", limit)


# --- the model call ----------------------------------------------------------------------------


class ModelCalls(AgentMiddleware[AgentState[Any], ToolContext, Any]):
    """Log, tally and guard every model call (the gateway's ``step``, around a LangChain model)."""

    def __init__(
        self,
        *,
        max_steps: int,
        task: str = "",
        prompt_id: str = "",
        provider: str = "",
        model: str = "",
    ) -> None:
        super().__init__()
        if max_steps < 1:
            raise ValueError("an agent needs at least one step")
        self._max_steps = max_steps
        self._task = task
        self._prompt_id = prompt_id
        self._provider = provider
        self._model = model

    def _who(self, ctx: ToolContext, request: ModelRequest[ToolContext]) -> tuple[str, str]:
        task = self._task or (ctx.agent.value if ctx.agent else "agent")
        if not ctx.prompt_id:
            ctx.prompt_id = self._prompt_id
        provider, model = self._provider, self._model
        if not provider:
            provider, model = identify(request.model)
        ctx.usage.provider, ctx.usage.model = provider, model
        return task, ctx.prompt_id

    def _log(self, ctx: ToolContext, task: str, attempt: int, **fields: Any) -> None:
        entry: dict[str, Any] = {
            "task": task,
            "prompt_id": ctx.prompt_id,
            "provider": ctx.usage.provider,
            "model": ctx.usage.model,
            "attempt": attempt,
            **fields,
        }
        call_log.info(json.dumps(entry, sort_keys=True), extra={"llm_call": entry})

    def _answer_now(self, request: ModelRequest[ToolContext], ctx: ToolContext) -> Any:
        """The budget is spent: one last call, no tools bound, that reads a transcript of what the
        tools returned. Tool blocks stay out of the history, so every provider accepts it."""
        ctx.usage.exhausted = True
        limit = ctx.config.context.max_transcript_chars
        first = request.messages[0] if request.messages else HumanMessage("")
        notes = HumanMessage(
            f"Tool results so far:\n{_transcript(request.messages, limit)}\n\n{ANSWER_NOW}"
        )
        return request.override(messages=[first, notes], tools=[], tool_choice=None)

    def _tally(self, usage: Usage, ai: BaseMessage | None) -> tuple[int, int]:
        metadata = getattr(ai, "usage_metadata", None) or {}
        tokens_in, tokens_out = (
            int(metadata.get("input_tokens", 0)),
            int(metadata.get("output_tokens", 0)),
        )
        usage.input_tokens += tokens_in
        usage.output_tokens += tokens_out
        usage.model_calls += 1
        return tokens_in, tokens_out

    async def awrap_model_call(
        self,
        request: ModelRequest[ToolContext],
        handler: Callable[[ModelRequest[ToolContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        ctx = _context(request.runtime)
        task, prompt_id = self._who(ctx, request)
        turns = sum(isinstance(m, AIMessage) for m in request.messages)
        if turns >= self._max_steps:
            request = self._answer_now(request, ctx)
        try:
            return await self._call(request, handler, ctx, task, prompt_id, attempt=1)
        except StructuredOutputValidationError as exc:
            # The answer did not validate: one re-ask with the problem, as the gateway did.
            problem, failed_text = _fields_only(exc), exc.ai_message.text
        retry: list[AnyMessage] = list(request.messages)
        if failed_text:
            retry.append(AIMessage(failed_text))
        retry.append(HumanMessage(RETRY_INSTRUCTION.format(error=problem)))
        try:
            return await self._call(
                request.override(messages=retry), handler, ctx, task, prompt_id, attempt=2
            )
        except StructuredOutputValidationError as again:
            raise AgentModelError(
                task,
                f"output failed schema validation after 2 attempts:\n{_fields_only(again)}",
                prompt_id,
            ) from None

    async def _call(
        self,
        request: ModelRequest[ToolContext],
        handler: Callable[[ModelRequest[ToolContext]], Awaitable[ModelResponse[Any]]],
        ctx: ToolContext,
        task: str,
        prompt_id: str,
        *,
        attempt: int,
    ) -> ModelResponse[Any]:
        started = time.perf_counter()
        ai: AIMessage | None = None
        response: ModelResponse[Any] | None = None
        invalid: StructuredOutputValidationError | None = None
        try:
            response = await handler(request)
            ai = _last_ai(response.result)
        except GraphBubbleUp:
            raise
        except StructuredOutputValidationError as exc:
            invalid, ai = exc, exc.ai_message
        except Exception as exc:
            self._log(
                ctx,
                task,
                attempt,
                input_tokens=0,
                output_tokens=0,
                latency_ms=_ms(started),
                success=False,
                error="provider_error",
            )
            raise AgentModelError(
                task, f"provider call failed: {_reason(exc)}", prompt_id
            ) from None

        tokens_in, tokens_out = self._tally(ctx.usage, ai)
        fields: dict[str, Any] = {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "latency_ms": _ms(started),
            # Names only: never the arguments, which can carry text from the case.
            "tools_called": [c["name"] for c in ai.tool_calls] if ai else [],
        }
        if ai is not None and _refused(ai):
            self._log(ctx, task, attempt, **fields, success=False, error="refused")
            raise AgentModelError(task, "the model declined the request", prompt_id)
        if ai is not None and _stop_reason(ai) in TRUNCATED:
            # A reply cut off at max_tokens may hold half a tool call or half an answer.
            self._log(ctx, task, attempt, **fields, success=False, error="truncated")
            raise AgentModelError(task, "output truncated at max_tokens", prompt_id)
        if invalid is not None:
            self._log(ctx, task, attempt, **fields, success=False, error="schema_validation")
            raise invalid
        self._log(ctx, task, attempt, **fields, success=True)
        assert response is not None
        return response


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


# --- after each turn ---------------------------------------------------------------------------


class StepLimits(AgentMiddleware[AgentState[Any], ToolContext, Any]):
    """No tool turns after the budget, and the ``require_tool`` reminder."""

    def __init__(self, *, max_steps: int, require_tool: str | None, reminder: str) -> None:
        super().__init__()
        self._max_steps = max_steps
        self._require_tool = require_tool
        self._reminder = reminder or (
            DEFAULT_REMINDER.format(tool=require_tool) if require_tool else ""
        )

    @hook_config(can_jump_to=["end", "model"])
    async def aafter_model(
        self, state: AgentState[Any], runtime: Runtime[ToolContext]
    ) -> dict[str, Any] | None:
        messages = _messages(state)
        ai = _last_ai(messages)
        if ai is None:
            return None
        ctx = _context(runtime)
        if ctx.usage.exhausted:
            # The answer-now turn: if the model still asks for tools, the run ends here.
            return {"jump_to": "end"} if ai.tool_calls else None
        if ai.tool_calls or self._require_tool is None:
            return None
        asked = any(
            c["name"] == self._require_tool
            for m in messages
            if isinstance(m, AIMessage)
            for c in m.tool_calls
        )
        reminded = any(isinstance(m, HumanMessage) and m.text == self._reminder for m in messages)
        turns = sum(isinstance(m, AIMessage) for m in messages)
        if asked or reminded or turns >= self._max_steps:
            return None
        return {"messages": [HumanMessage(self._reminder)], "jump_to": "model"}


# --- the tool call -----------------------------------------------------------------------------


def _problems(exc: ValidationError) -> str:
    # Field names and reasons only: never echo the value back.
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    )


class ToolCalls(AgentMiddleware[AgentState[Any], ToolContext, Any]):
    """Run every tool call safely and put it on the audit trail (Feature Design 6.5)."""

    def __init__(self, *, max_calls_per_turn: int) -> None:
        super().__init__()
        if max_calls_per_turn < 1:
            raise ValueError("an agent needs at least one tool call per turn")
        self._cap = max_calls_per_turn

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        ctx = _context(request.runtime)
        call = request.tool_call
        name, call_id = call["name"], str(call["id"])
        started = time.perf_counter()

        def reply(content: str, *, error: bool, artifact: Any = None) -> ToolMessage:
            text = fit(content, ctx.config.tools.max_result_chars)
            return ToolMessage(
                content="\n".join(clean_text(line) for line in text.split("\n")),
                name=name,
                tool_call_id=call_id,
                artifact=artifact,
                status="error" if error else "success",
            )

        # Over the per-turn cap, or the same call twice: answered, not run, not recorded.
        if (why := _tool_refusal(_messages(request.state), call_id, self._cap)) is not None:
            return reply(why, error=True)

        tool = request.tool
        if tool is None:  # not one of this agent's tools: the tool node names the ones it has
            result = await handler(request)
            if isinstance(result, ToolMessage):
                return reply(result.text, error=True)
            return result

        arguments: dict[str, Any] = {}
        output: Any = None
        failure: str | None = None
        message: ToolMessage | Command[Any]
        schema = tool.args_schema
        if isinstance(schema, type) and "runtime" in getattr(schema, "model_fields", {}):
            schema = tool.tool_call_schema  # a tool with no arguments of its own: no ``runtime``
        try:
            args: dict[str, Any] = dict(call["args"])
            if isinstance(schema, type) and issubclass(schema, BaseModel):
                try:
                    args = schema.model_validate(call["args"]).model_dump(mode="json")
                except ValidationError as exc:
                    raise _BadArguments(_problems(exc)) from None
            audit = (tool.metadata or {}).get("audit") or (tool.extras or {}).get("audit")
            arguments = audit(args) if callable(audit) else args
            result = await handler(request)
            if not isinstance(result, ToolMessage):
                return result
            if result.status == "error":  # the tool node's own error text can quote the arguments
                raise _BadArguments("the arguments could not be used")
            output = result.artifact
            ctx.computed_numbers |= set(getattr(output, "numbers", ()))
            message = reply(result.text, error=False, artifact=output)
        except _BadArguments as exc:
            arguments, failure = {}, f"invalid arguments: {exc}"
            message = reply(failure, error=True)
        except GraphBubbleUp:
            raise
        except ToolError as exc:
            failure = str(exc)
            message = reply(failure, error=True)
        except Exception as exc:
            # The class only: a message can carry text from the case.
            logger.warning("tool %s failed case=%s: %s", name, ctx.case_id, type(exc).__name__)
            failure = f"the tool failed ({type(exc).__name__})"
            message = reply(failure, error=True)

        ctx.usage.tool_calls += 1
        await self._record(ctx, name, arguments, output, failure, _ms(started))
        return message

    async def _record(
        self,
        ctx: ToolContext,
        tool: str,
        arguments: dict[str, Any],
        output: Any,
        error: str | None,
        duration_ms: int,
    ) -> None:
        if ctx.run is None or ctx.agent is None:
            return  # nothing to attach the row to (a test, or a run with no audit trail)
        try:
            async with ctx.lock:
                await report_writer.record_tool_call(
                    ctx.session,
                    ctx.run,
                    ctx.agent,
                    tool,
                    scope=ctx.scope,
                    arguments=arguments,
                    result_summary=getattr(output, "summary", None),
                    evidence_refs=list(getattr(output, "evidence_refs", ())),
                    error=error,
                    duration_ms=duration_ms,
                )
        except Exception as exc:  # the audit must never stop the run
            logger.warning("tool call not recorded: %s", type(exc).__name__)


class _BadArguments(Exception):
    """The model's arguments do not fit the tool's schema."""


# --- the one entry point -----------------------------------------------------------------------


def agent_middleware(
    *,
    max_steps: int,
    max_calls_per_turn: int,
    require_tool: str | None = None,
    reminder: str = "",
    task: str = "",
    prompt_id: str = "",
    provider: str = "",
    model: str = "",
) -> list[AgentMiddleware[Any, ToolContext, Any]]:
    """The middleware every agent gets: ``create_agent(..., middleware=agent_middleware(...))``.

    ``max_steps`` is how many model turns may ask for tools; ``max_calls_per_turn`` caps the tool
    calls one turn may make. ``require_tool`` names a tool the answer depends on: an agent that
    stops without having asked for it gets ``reminder`` once. ``task``, ``prompt_id``, ``provider``
    and ``model`` label the call log; ``task`` falls back to the agent's name on ``ToolContext``.
    """
    return [
        ModelCalls(
            max_steps=max_steps,
            task=task,
            prompt_id=prompt_id,
            provider=provider,
            model=model,
        ),
        StepLimits(max_steps=max_steps, require_tool=require_tool, reminder=reminder),
        ToolCalls(max_calls_per_turn=max_calls_per_turn),
    ]
