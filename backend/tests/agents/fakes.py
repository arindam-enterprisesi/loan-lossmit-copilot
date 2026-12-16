"""A scripted chat model for agent tests: replays the replies you give it, in order.

It stands in for ``app.llm.models.get_model`` (every pillar's tests use it through
``model_override``). It supports ``bind_tools`` and a provider-style structured answer (its reply is
the JSON text), records the messages of every call, and raises an exception turn as it comes.

    model = script(
        reply(calls=[call("count", {"word": "abc"})]),    # turn 1: asks for a tool
        reply(text='{"answer": "3"}'),                    # turn 2: the answer
    )
    ...
    assert model.names_bound[0] == ["count"]
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import Any, cast

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, ConfigDict, Field

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.tools.context import ToolContext

Turn = AIMessage | Exception


def call(
    name: str, args: dict[str, Any] | None = None, call_id: str | None = None
) -> dict[str, Any]:
    """One tool call the model asks for."""
    return {
        "name": name,
        "args": args or {},
        "id": call_id or f"call_{uuid.uuid4().hex[:8]}",
        "type": "tool_call",
    }


def reply(
    text: str = "",
    *,
    calls: Sequence[dict[str, Any]] = (),
    input_tokens: int = 10,
    output_tokens: int = 3,
    stop: str | None = None,
    stop_key: str = "stop_reason",
    refusal: str | None = None,
) -> AIMessage:
    """One model turn: text and/or tool calls, with token usage and an optional stop reason."""
    metadata = {stop_key: stop} if stop else {}
    return AIMessage(
        content=text,
        tool_calls=list(calls),
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
        response_metadata=metadata,
        additional_kwargs={"refusal": refusal} if refusal else {},
    )


class ScriptedChatModel(BaseChatModel):
    """Replays ``turns`` (an ``AIMessage``, or an exception to raise) one per call."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    turns: list[Any] = Field(default_factory=list)
    provider: str = "scripted"
    model_name: str = "scripted-1"
    calls_seen: list[list[BaseMessage]] = Field(default_factory=list)  # messages of each call
    names_bound: list[list[str]] = Field(default_factory=list)  # tool names bound at each bind
    profile: Any = Field(default_factory=lambda: {"structured_output": True, "tool_calling": True})

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> Any:
        return {"ls_provider": self.provider, "ls_model_name": self.model_name}

    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any) -> Any:
        names = [getattr(t, "name", None) or t.get("name") or t["function"]["name"] for t in tools]
        self.names_bound.append(names)
        return self

    def with_structured_output(
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Any:
        def parse(message: AIMessage) -> Any:
            parsed = schema.model_validate_json(message.text)
            return {"raw": message, "parsed": parsed} if include_raw else parsed

        return cast(Runnable[Any, Any], self | RunnableLambda(parse))

    def _next(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls_seen.append(list(messages))
        if not self.turns:
            raise AssertionError("the scripted model has no turn left for this call")
        turn: Turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next(messages))])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next(messages))])


def script(*turns: Turn | str, **fields: Any) -> ScriptedChatModel:
    """A model that replays ``turns``; a plain string is a text-only reply."""
    return ScriptedChatModel(turns=[reply(t) if isinstance(t, str) else t for t in turns], **fields)


def model_factory(model: ScriptedChatModel) -> Callable[[str, str | None], ScriptedChatModel]:
    """The shape ``app.llm.models.model_override`` takes: every task gets this model."""
    return lambda task, provider=None: model


def agents_config(**tool_changes: Any) -> AgentsConfig:
    """The agents config, with some tool budgets changed for a test (``max_result_chars=40``)."""
    config = get_agents_config()
    return config.model_copy(update={"tools": config.tools.model_copy(update=tool_changes)})


def make_context(**changes: Any) -> ToolContext:
    """A ``ToolContext`` with no database: a stand-in session and an empty store."""
    values: dict[str, Any] = {
        "session": SimpleNamespace(),
        "case_id": uuid.uuid4(),
        "config": get_agents_config(),
        "store": SimpleNamespace(),
    }
    values.update(changes)
    return ToolContext(**values)


class Said(BaseModel):
    """A small answer schema for tests."""

    answer: str
