"""Gemini and OpenAI adapters through LangChain chat models with structured output.

Both use ``with_structured_output(method="json_schema", include_raw=True)``:
the provider constrains the reply to the schema, and the gateway validates the
raw text itself, so all four providers share one validation and retry path.
A tool turn (``request.tools``, no ``output_model``) uses ``bind_tools`` instead and reads the
model's ``tool_calls`` back.

Task options read from config (all optional):
  openai:  reasoning_effort (minimal | low | medium | high)
  gemini:  thinking_budget (tokens; 0 turns thinking off where the model allows)
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from typing import Any

from app.llm.types import AdapterRequest, AdapterResponse, ProviderCallError, ToolCall

ChatModelFactory = Callable[[AdapterRequest], Any]

_TRUNCATED_REASONS = {"length", "max_tokens", "MAX_TOKENS"}
_REFUSED_REASONS = {"content_filter", "SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION"}


def _to_langchain_messages(request: AdapterRequest) -> list[Any]:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

    messages: list[Any] = [SystemMessage(request.system)] if request.system else []
    for m in request.messages:
        if m.role == "assistant":
            calls = [
                {"id": c.id, "name": c.name, "args": c.arguments, "type": "tool_call"}
                for c in m.tool_calls
            ]
            messages.append(AIMessage(m.content, tool_calls=calls))
            continue
        for result in m.tool_results:  # each result is its own message, before any text
            messages.append(
                ToolMessage(
                    result.content,
                    tool_call_id=result.call_id,
                    status="error" if result.is_error else "success",
                )
            )
        if m.content or not m.tool_results:
            messages.append(HumanMessage(m.content))
    return messages


def _tool_definitions(request: AdapterRequest) -> list[dict[str, Any]]:
    """The OpenAI function format, which LangChain turns into each provider's own."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in request.tools
    ]


class LangChainAdapter:
    def __init__(self, name: str, factory: ChatModelFactory) -> None:
        self.name = name
        self._factory = factory

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        try:
            chat_model = self._factory(request)
            if request.output_model is None:  # a tool turn: tools bound, no response schema
                runnable = (
                    chat_model.bind_tools(_tool_definitions(request))
                    if request.tools
                    else chat_model
                )
                raw = await runnable.ainvoke(_to_langchain_messages(request))
            else:
                runnable = chat_model.with_structured_output(
                    request.output_model, method="json_schema", include_raw=True
                )
                raw = (await runnable.ainvoke(_to_langchain_messages(request)))["raw"]
        except ProviderCallError:
            raise
        except Exception as exc:
            # LangChain integrations raise each SDK's own error types. Report the
            # type only: provider messages can echo request content.
            status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
            reason = type(exc).__name__ + (f" (HTTP {status})" if status else "")
            retryable = isinstance(status, int) and (status == 429 or status >= 500)
            raise ProviderCallError(self.name, reason, retryable=retryable) from exc

        usage = getattr(raw, "usage_metadata", None) or {}
        metadata = getattr(raw, "response_metadata", None) or {}
        finish = str(metadata.get("finish_reason") or metadata.get("stop_reason") or "")
        refusal = (getattr(raw, "additional_kwargs", None) or {}).get("refusal")
        tool_calls = tuple(
            # Some providers (Gemini) give no call ID; make one so the result can be paired.
            ToolCall(
                id=str(call.get("id") or f"call_{uuid.uuid4().hex[:12]}"),
                name=call["name"],
                arguments=dict(call.get("args") or {}),
            )
            for call in (getattr(raw, "tool_calls", None) or [])
        )
        return AdapterResponse(
            text=raw.text,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            refused=bool(refusal) or finish in _REFUSED_REASONS,
            truncated=finish in _TRUNCATED_REASONS,
            tool_calls=tool_calls,
        )


def _require_env(provider: str, var: str) -> None:
    if not os.environ.get(var):
        raise ProviderCallError(provider, f"{var} is not set")


def openai_chat_model(request: AdapterRequest) -> Any:
    from langchain_openai import ChatOpenAI

    _require_env("openai", "OPENAI_API_KEY")

    kwargs: dict[str, Any] = {"model": request.model, "max_tokens": request.max_tokens}
    if request.temperature is not None:
        kwargs["temperature"] = request.temperature
    if effort := request.options.get("reasoning_effort"):
        kwargs["reasoning_effort"] = effort
    return ChatOpenAI(**kwargs)  # reads OPENAI_API_KEY


def gemini_chat_model(request: AdapterRequest) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI

    _require_env("gemini", "GOOGLE_API_KEY")

    kwargs: dict[str, Any] = {"model": request.model, "max_output_tokens": request.max_tokens}
    if request.temperature is not None:
        kwargs["temperature"] = request.temperature
    if (budget := request.options.get("thinking_budget")) is not None:
        kwargs["thinking_budget"] = budget
    return ChatGoogleGenerativeAI(**kwargs)  # reads GOOGLE_API_KEY


def openai_adapter() -> LangChainAdapter:
    return LangChainAdapter("openai", openai_chat_model)


def gemini_adapter() -> LangChainAdapter:
    return LangChainAdapter("gemini", gemini_chat_model)
