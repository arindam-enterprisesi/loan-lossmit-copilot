"""The LLM Gateway (CPS-02): the only route from application code to a model.

Every call is a named, versioned prompt plus a Pydantic output model. The
gateway picks provider and model from config, validates the output, retries
once with the validation error, and logs the call without document text.

``run`` gives a schema-checked answer. ``step`` gives one turn of a tool conversation (the model
asks for tools or answers in text); the caller runs the tools and owns the loop. ``embed`` turns
texts into vectors with the model named under ``embeddings`` in llm.yaml.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm import tracing
from app.llm.config import ConfigError, EmbeddingConfig, LLMConfig, TaskConfig, load_llm_config
from app.llm.embeddings import Embedder, EmbeddingResult
from app.llm.prompts import PromptError, load_prompt
from app.llm.routing import Tier, apply_tier
from app.llm.types import (
    AdapterRequest,
    AdapterResponse,
    Message,
    ProviderAdapter,
    ProviderCallError,
    ToolCall,
    ToolResult,
    ToolSpec,
)

T = TypeVar("T", bound=BaseModel)

call_log = logging.getLogger("app.llm.calls")

MAX_ATTEMPTS = 2  # the first call plus one retry on schema failure

RETRY_INSTRUCTION = (
    "Your previous reply did not match the required output schema.\n"
    "Validation error:\n{error}\n"
    "Reply again with only output that matches the schema exactly."
)


class GatewayError(Exception):
    """A gateway call could not produce a valid output."""

    def __init__(self, task: str, prompt_id: str, reason: str) -> None:
        super().__init__(f"[{task} / {prompt_id}] {reason}")
        self.task = task
        self.prompt_id = prompt_id
        self.reason = reason


@dataclass(frozen=True)
class GatewayResult(Generic[T]):
    output: T
    task: str
    prompt_id: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    attempts: int


@dataclass(frozen=True)
class StepResult:
    """One turn of a tool conversation: the model asked for tools, or answered in text."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    task: str
    prompt_id: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int

    @property
    def message(self) -> Message:
        """The model's turn, as it goes back into the history."""
        return Message("assistant", self.text, tool_calls=self.tool_calls)

    def extend(self, history: Sequence[Message], results: Sequence[ToolResult]) -> list[Message]:
        """``history`` plus this turn and, when tools were run, their results as the next turn."""
        messages = [*history, self.message]
        if results:
            messages.append(Message("user", "", tool_results=tuple(results)))
        return messages


def _validation_message(exc: ValidationError) -> str:
    # Field locations and error types only: never echo the input values back.
    lines = [
        f"- {'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    ]
    return "\n".join(lines)


EmbedderFactory = Callable[[EmbeddingConfig], Embedder]


def _default_embedder(settings: EmbeddingConfig) -> Embedder:
    from app.llm.env import load_provider_env

    load_provider_env()
    return Embedder(settings)


class Gateway:
    def __init__(
        self,
        adapters: Mapping[str, ProviderAdapter],
        config: LLMConfig | Callable[[], LLMConfig],
        prompts_dir: Path | None = None,
        embedder_factory: EmbedderFactory | None = None,
    ) -> None:
        self._adapters = dict(adapters)
        self._config = config
        self._prompts_dir = prompts_dir
        self._embedder_factory = embedder_factory or _default_embedder
        self._embedder: Embedder | None = None

    @property
    def config(self) -> LLMConfig:
        return self._config() if callable(self._config) else self._config

    def _task_config(self, task: str, provider: str | None, tier: Tier | None) -> TaskConfig:
        return apply_tier(self.config.for_task(task, provider), tier)

    def _log(self, **fields: Any) -> None:
        call_log.info(json.dumps(fields, sort_keys=True), extra={"llm_call": fields})

    async def embed(
        self, task: str, texts: Sequence[str], *, kind: Literal["documents", "query"]
    ) -> EmbeddingResult:
        """Embed ``texts`` with the configured embedding model; a query takes exactly one text.

        The log holds counts, never text, and a failure carries only the error's class name: a
        provider's message can quote what was sent.
        """
        if kind == "query" and len(texts) != 1:
            raise ValueError("a query embedding takes exactly one text")
        settings = self.config.embeddings
        if settings is None:
            raise GatewayError(task, "embeddings", "llm.yaml has no 'embeddings' section")
        log_fields: dict[str, Any] = {
            "task": task,
            "provider": settings.provider,
            "model": settings.model,
            "count": len(texts),
            "dimension": settings.dimensions,
        }
        started = time.perf_counter()
        try:
            # A new embedder when the settings change, so a changed model needs no restart.
            if self._embedder is None or self._embedder.config != settings:
                self._embedder = self._embedder_factory(settings)
            if kind == "query":
                result = await self._embedder.embed_query(texts[0])
            else:
                result = await self._embedder.embed_documents(texts)
        except Exception as exc:
            error = type(exc).__name__
            self._log(
                **log_fields,
                latency_ms=round((time.perf_counter() - started) * 1000),
                success=False,
                error=error,
            )
            raise GatewayError(task, "embeddings", f"embedding failed: {error}") from None
        log_fields["dimension"] = result.dimension
        self._log(
            **log_fields, latency_ms=round((time.perf_counter() - started) * 1000), success=True
        )
        return result

    async def run(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        output_model: type[T],
        *,
        provider: str | None = None,
        tier: Tier | None = None,
    ) -> GatewayResult[T]:
        """Run one call. ``provider`` overrides the configured provider (smoke, evaluation);
        ``tier`` picks the model routing.yaml names for it."""
        with tracing.span(
            f"llm.{task}",
            inputs={"prompt_id": prompt_id, "variables": variables},
            metadata={"task": task, "prompt_id": prompt_id},
        ) as traced:
            result = await self._run(
                task, prompt_id, variables, output_model, provider=provider, tier=tier
            )
            traced.end(
                outputs={
                    "output": result.output.model_dump(mode="json"),
                    "provider": result.provider,
                    "model": result.model,
                    "attempts": result.attempts,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                }
            )
            return result

    async def _run(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        output_model: type[T],
        *,
        provider: str | None = None,
        tier: Tier | None = None,
    ) -> GatewayResult[T]:
        try:
            rendered = load_prompt(prompt_id, self._prompts_dir).render(variables)
        except PromptError as exc:
            raise GatewayError(task, prompt_id, str(exc)) from exc

        try:
            settings = self._task_config(task, provider, tier)
        except ConfigError as exc:
            raise GatewayError(task, prompt_id, str(exc)) from exc
        adapter = self._adapters.get(settings.provider)
        if adapter is None:
            raise GatewayError(task, prompt_id, f"no adapter for provider '{settings.provider}'")

        messages = [Message("user", rendered.user)]
        total_in = total_out = 0
        started = time.perf_counter()
        last_error = "no attempt made"

        for attempt in range(1, MAX_ATTEMPTS + 1):
            request = AdapterRequest(
                model=settings.model,
                system=rendered.system,
                messages=list(messages),
                output_model=output_model,
                max_tokens=settings.max_tokens,
                temperature=settings.temperature,
                options=dict(settings.options),
            )
            call_started = time.perf_counter()
            log_fields: dict[str, Any] = {
                "task": task,
                "prompt_id": prompt_id,
                "provider": settings.provider,
                "model": settings.model,
                "attempt": attempt,
            }
            try:
                response: AdapterResponse = await adapter.complete(request)
            except ProviderCallError as exc:
                self._log(
                    **log_fields,
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=round((time.perf_counter() - call_started) * 1000),
                    success=False,
                    error="provider_error",
                )
                raise GatewayError(task, prompt_id, f"provider call failed: {exc.reason}") from exc

            total_in += response.input_tokens
            total_out += response.output_tokens
            log_fields.update(
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                latency_ms=round((time.perf_counter() - call_started) * 1000),
            )

            if response.refused:
                self._log(**log_fields, success=False, error="refused")
                raise GatewayError(task, prompt_id, "the model declined the request")

            try:
                output = output_model.model_validate_json(response.text)
            except ValidationError as exc:
                last_error = _validation_message(exc)
                if response.truncated:
                    last_error = f"output truncated at max_tokens\n{last_error}"
                self._log(**log_fields, success=False, error="schema_validation")
                if response.text:
                    messages.append(Message("assistant", response.text))
                messages.append(Message("user", RETRY_INSTRUCTION.format(error=last_error)))
                continue

            self._log(**log_fields, success=True)
            return GatewayResult(
                output=output,
                task=task,
                prompt_id=prompt_id,
                provider=settings.provider,
                model=settings.model,
                input_tokens=total_in,
                output_tokens=total_out,
                latency_ms=round((time.perf_counter() - started) * 1000),
                attempts=attempt,
            )

        raise GatewayError(
            task,
            prompt_id,
            f"output failed schema validation after {MAX_ATTEMPTS} attempts:\n{last_error}",
        )

    async def step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[ToolSpec],
        *,
        history: Sequence[Message] = (),
        provider: str | None = None,
        tier: Tier | None = None,
    ) -> StepResult:
        """Run one turn of a tool conversation.

        The model either asks for tools (``tool_calls``) or answers in plain text. The caller runs
        the tools, builds the next ``history`` with ``StepResult.extend`` and calls again, so the
        caller owns the loop, its step budget and its checks. There is no schema and no retry here:
        the schema-checked answer is a separate ``run`` call. Whether the tools asked for exist, and
        whether their arguments are valid, is for the caller to check.
        """
        with tracing.span(
            f"llm.{task}.step",
            inputs={
                "prompt_id": prompt_id,
                "variables": variables,
                "tools": [t.name for t in tools],
            },
            metadata={"task": task, "prompt_id": prompt_id},
        ) as traced:
            result = await self._step(
                task, prompt_id, variables, tools, history=history, provider=provider, tier=tier
            )
            traced.end(
                outputs={
                    "text": result.text,
                    "tools_called": [c.name for c in result.tool_calls],
                    "provider": result.provider,
                    "model": result.model,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                }
            )
            return result

    async def _step(
        self,
        task: str,
        prompt_id: str,
        variables: dict[str, Any],
        tools: Sequence[ToolSpec],
        *,
        history: Sequence[Message] = (),
        provider: str | None = None,
        tier: Tier | None = None,
    ) -> StepResult:
        try:
            rendered = load_prompt(prompt_id, self._prompts_dir).render(variables)
        except PromptError as exc:
            raise GatewayError(task, prompt_id, str(exc)) from exc
        try:
            settings = self._task_config(task, provider, tier)
        except ConfigError as exc:
            raise GatewayError(task, prompt_id, str(exc)) from exc
        adapter = self._adapters.get(settings.provider)
        if adapter is None:
            raise GatewayError(task, prompt_id, f"no adapter for provider '{settings.provider}'")

        request = AdapterRequest(
            model=settings.model,
            system=rendered.system,
            messages=[Message("user", rendered.user), *history],
            output_model=None,
            max_tokens=settings.max_tokens,
            temperature=settings.temperature,
            options=dict(settings.options),
            tools=tuple(tools),
        )
        started = time.perf_counter()
        log_fields: dict[str, Any] = {
            "task": task,
            "prompt_id": prompt_id,
            "provider": settings.provider,
            "model": settings.model,
            "attempt": 1,
        }
        try:
            response = await adapter.complete(request)
        except ProviderCallError as exc:
            self._log(
                **log_fields,
                input_tokens=0,
                output_tokens=0,
                latency_ms=round((time.perf_counter() - started) * 1000),
                success=False,
                error="provider_error",
            )
            raise GatewayError(task, prompt_id, f"provider call failed: {exc.reason}") from exc

        latency_ms = round((time.perf_counter() - started) * 1000)
        log_fields.update(
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=latency_ms,
            # Names only: never the arguments, which can carry text from the case.
            tools_called=[c.name for c in response.tool_calls],
        )
        if response.refused:
            self._log(**log_fields, success=False, error="refused")
            raise GatewayError(task, prompt_id, "the model declined the request")
        if response.truncated:
            # A reply cut off at max_tokens may hold half a tool call, so it is never used.
            self._log(**log_fields, success=False, error="truncated")
            raise GatewayError(task, prompt_id, "output truncated at max_tokens")

        self._log(**log_fields, success=True)
        return StepResult(
            text=response.text,
            tool_calls=response.tool_calls,
            task=task,
            prompt_id=prompt_id,
            provider=settings.provider,
            model=settings.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=latency_ms,
        )


_default_gateway: Gateway | None = None


def default_adapters() -> dict[str, ProviderAdapter]:
    # Adapters create their clients on first use, so a missing key for one
    # provider never blocks the others. Host-run scripts get their keys from .env.
    from app.llm.env import load_provider_env

    load_provider_env()
    from app.llm.adapters.anthropic import AnthropicAdapter, BedrockClaudeAdapter
    from app.llm.adapters.langchain import gemini_adapter, openai_adapter

    return {
        "anthropic": AnthropicAdapter(),
        "bedrock": BedrockClaudeAdapter(),
        "gemini": gemini_adapter(),
        "openai": openai_adapter(),
    }


def get_gateway() -> Gateway:
    global _default_gateway
    if _default_gateway is None:
        _default_gateway = Gateway(default_adapters(), load_llm_config)
    return _default_gateway


async def run(
    task: str,
    prompt_id: str,
    variables: dict[str, Any],
    output_model: type[T],
    *,
    provider: str | None = None,
) -> GatewayResult[T]:
    """Run one structured-output call through the default gateway."""
    return await get_gateway().run(task, prompt_id, variables, output_model, provider=provider)
