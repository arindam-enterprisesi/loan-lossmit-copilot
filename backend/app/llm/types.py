"""Provider-neutral types shared by the gateway and every provider adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may ask for: a name, what it does and the JSON Schema of its arguments."""

    name: str
    description: str
    input_schema: dict[str, Any]

    @classmethod
    def from_model(cls, name: str, description: str, args_model: type[BaseModel]) -> ToolSpec:
        return cls(name, description, args_model.model_json_schema())


@dataclass(frozen=True)
class ToolCall:
    """The model asking for a tool. ``id`` pairs the call with its result."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    """What the caller got from running a tool, sent back for the call with the same ``id``."""

    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Message:
    """One turn. An assistant turn may carry tool calls; the user turn after it, the results."""

    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()


@dataclass(frozen=True)
class AdapterRequest:
    """One call, already rendered from a prompt template: a structured-output call (``output_model``
    set) or one turn of a tool conversation (``output_model`` None, ``tools`` given)."""

    model: str
    system: str
    messages: list[Message]
    output_model: type[BaseModel] | None
    max_tokens: int
    temperature: float | None  # None: do not send a temperature
    options: dict[str, Any] = field(default_factory=dict)
    tools: tuple[ToolSpec, ...] = ()


@dataclass(frozen=True)
class AdapterResponse:
    """What a provider returned. The gateway, not the adapter, validates ``text``."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    refused: bool = False
    truncated: bool = False
    tool_calls: tuple[ToolCall, ...] = ()


class ProviderCallError(Exception):
    """The provider call itself failed (network, auth, rate limit, server error)."""

    def __init__(self, provider: str, reason: str, *, retryable: bool = False) -> None:
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason
        self.retryable = retryable


@runtime_checkable
class ProviderAdapter(Protocol):
    """One implementation per model provider. Only ``app.llm.adapters`` implements it."""

    name: str

    async def complete(self, request: AdapterRequest) -> AdapterResponse: ...
