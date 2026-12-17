"""Chat models for agents: ``get_model(task)`` returns a LangChain chat model set up from llm.yaml.

Agents (``app/agents``) get their model only here; every other model call goes through
``app.llm.gateway.run``. This is the one place besides the adapters that imports a provider
package, so rule 7 (CLAUDE.md) holds: the provider packages are imported only under ``app/llm``.

Resolution (provider, model, temperature, max tokens, options) is ``LLMConfig.for_task``, the same
as the gateway. Options read from config, all optional:
  effort           (bedrock, anthropic) low | medium | high | xhigh | max;
                   not sent to NO_EFFORT_MODELS
  reasoning_effort (openai)
  thinking_budget  (gemini)
A temperature of None is never sent: current Claude models reject it.

``get_model`` is cheap and makes no network call. Tests replace it with ``model_override``.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel

from app.llm.adapters.anthropic import NO_EFFORT_MODELS
from app.llm.config import ConfigError, TaskConfig, load_llm_config
from app.llm.env import load_provider_env
from app.llm.prompts import PromptError, load_prompt
from app.llm.routing import Tier, apply_tier

__all__ = [
    "ModelFactory",
    "PromptError",
    "describe_model",
    "get_model",
    "is_overridden",
    "model_override",
    "render_prompt",
    "set_model_override",
]

ModelFactory = Callable[[str, str | None], BaseChatModel]

# llm.yaml provider name -> the name init_chat_model knows it by.
_LANGCHAIN_PROVIDER = {
    "bedrock": "bedrock_converse",
    "anthropic": "anthropic",
    "gemini": "google_genai",
    "openai": "openai",
}

_override: ModelFactory | None = None


def set_model_override(factory: ModelFactory | None) -> None:
    """Test seam: while set, ``get_model`` returns ``factory(task, provider)``. None clears it."""
    global _override
    _override = factory


@contextmanager
def model_override(factory: ModelFactory) -> Iterator[None]:
    """Use ``factory`` in place of real models inside the ``with`` block, then restore."""
    global _override
    previous = _override
    _override = factory
    try:
        yield
    finally:
        _override = previous


def is_overridden() -> bool:
    """Whether a test has put its own models in place (``model_override``)."""
    return _override is not None


def describe_model(
    task: str, provider: str | None = None, *, tier: Tier | None = None
) -> tuple[str, str]:
    """(provider, model id) the task runs on, for the run log. No model is built."""
    cfg = apply_tier(load_llm_config().for_task(task, provider), tier)
    return cfg.provider, cfg.model


def render_prompt(prompt_id: str, variables: dict[str, Any]) -> tuple[str, str]:
    """(system, user) text of a versioned prompt; a missing or unused variable is a PromptError."""
    rendered = load_prompt(prompt_id).render(variables)
    return rendered.system, rendered.user


def _require_env(provider: str, var: str) -> None:
    if not os.environ.get(var):
        raise ConfigError(f"{provider}: {var} is not set")


def _takes_effort(model: str) -> bool:
    return not any(name in model for name in NO_EFFORT_MODELS)


def _bedrock_kwargs(cfg: TaskConfig) -> dict[str, Any]:
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if not region:
        raise ConfigError("bedrock: AWS_REGION is not set")
    kwargs: dict[str, Any] = {"region_name": region, "max_tokens": cfg.max_tokens}
    if cfg.temperature is not None:
        kwargs["temperature"] = cfg.temperature
    if _takes_effort(cfg.model) and (effort := cfg.options.get("effort")):
        # Set directly rather than through reasoning_effort, which also turns on adaptive thinking.
        kwargs["additional_model_request_fields"] = {"output_config": {"effort": effort}}
    return kwargs


def _anthropic_kwargs(cfg: TaskConfig) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"max_tokens": cfg.max_tokens}  # reads ANTHROPIC_API_KEY
    if cfg.temperature is not None:
        kwargs["temperature"] = cfg.temperature
    if _takes_effort(cfg.model) and (effort := cfg.options.get("effort")):
        kwargs["effort"] = effort
    return kwargs


def _gemini_kwargs(cfg: TaskConfig) -> dict[str, Any]:
    _require_env("gemini", "GOOGLE_API_KEY")
    kwargs: dict[str, Any] = {"max_output_tokens": cfg.max_tokens}
    if cfg.temperature is not None:
        kwargs["temperature"] = cfg.temperature
    if (budget := cfg.options.get("thinking_budget")) is not None:
        kwargs["thinking_budget"] = budget
    return kwargs


def _openai_kwargs(cfg: TaskConfig) -> dict[str, Any]:
    _require_env("openai", "OPENAI_API_KEY")
    kwargs: dict[str, Any] = {"max_tokens": cfg.max_tokens}
    if cfg.temperature is not None:
        kwargs["temperature"] = cfg.temperature
    if effort := cfg.options.get("reasoning_effort"):
        kwargs["reasoning_effort"] = effort
    return kwargs


_KWARGS: dict[str, Callable[[TaskConfig], dict[str, Any]]] = {
    "bedrock": _bedrock_kwargs,
    "anthropic": _anthropic_kwargs,
    "gemini": _gemini_kwargs,
    "openai": _openai_kwargs,
}


def get_model(task: str, provider: str | None = None, *, tier: Tier | None = None) -> BaseChatModel:
    """The chat model for a task as llm.yaml sets it up. ``provider`` overrides the task's own;
    ``tier`` picks the model routing.yaml names for it."""
    if _override is not None:
        return _override(task, provider)
    load_provider_env()  # a host-run script gets its keys from .env, as the gateway's adapters do
    cfg = apply_tier(load_llm_config().for_task(task, provider), tier)
    if cfg.provider not in _KWARGS:
        raise ConfigError(f"provider '{cfg.provider}' is not supported for agent models")
    model: BaseChatModel = init_chat_model(
        cfg.model,
        model_provider=_LANGCHAIN_PROVIDER[cfg.provider],
        **_KWARGS[cfg.provider](cfg),
    )
    return model
