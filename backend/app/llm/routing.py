"""Model routing: which tier of model a piece of work runs on (docs/model-routing-plan.md).

A tier is ``light`` or ``standard``; ``config/routing.yaml`` names the model of each for a
provider. With no tier, a task runs on the model ``llm.yaml`` gives it.

Sub-agents are routed by code (``app.agents.common.escalate``). A question to an assistant is
routed by a decision model, ``route_question``, which never raises: anything unclear gives the
fallback tier. The log holds the tier, the reason and the time, never the question.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.llm.config import TaskConfig
from app.llm.decider import DeciderError, ask
from app.llm.env import load_provider_env
from app.settings import get_settings

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "routing.yaml"

Tier = Literal["light", "standard"]
LIGHT: Tier = "light"
STANDARD: Tier = "standard"
RedoReason = Literal["error", "nothing_found", "removed_by_checks", "budget_spent"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TierModel(_Strict):
    model: str
    options: dict[str, Any] = Field(default_factory=dict)


class Subagents(_Strict):
    tasks: list[str]
    redo_on: list[RedoReason]


class Assistants(_Strict):
    tasks: list[str]
    light_min_probability: float = Field(ge=0, le=1)
    fallback_tier: Tier
    instructions: str
    criteria: dict[Tier, str]


class DeciderOption(_Strict):
    url: str
    model: str
    key_env: str | None = None


class Decider(_Strict):
    use: str
    timeout_seconds: float = Field(gt=0)
    options: dict[str, DeciderOption]


class PassMarks(_Strict):
    min_agreement: Decimal
    max_hard_to_light: Decimal
    max_p95_seconds: Decimal


class RoutingConfig(_Strict):
    version: str
    label: Literal["illustrative", "authoritative"]
    enabled: bool
    tiers: dict[str, dict[Tier, TierModel]]
    subagents: Subagents
    assistants: Assistants
    decider: Decider
    pass_marks: PassMarks


@lru_cache
def load_routing_config(path: Path = DEFAULT_PATH) -> RoutingConfig:
    return RoutingConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


# What the person who asked chose for this request or job ("Use model routing"); None: no choice.
_choice: ContextVar[bool | None] = ContextVar("model_routing_choice", default=None)


@contextlib.contextmanager
def routing_choice(wanted: bool | None) -> Iterator[None]:
    """Inside the block ``routing_enabled`` answers ``wanted``; None leaves the server's setting."""
    token = _choice.set(wanted)
    try:
        yield
    finally:
        _choice.reset(token)


def routing_args(wanted: bool | None) -> tuple[str, ...]:
    """The extra argument a queued job carries for the choice: none when none was made."""
    return () if wanted is None else ("on" if wanted else "off",)


def routing_wanted(argument: str | None) -> bool | None:
    """The choice back from a job's argument."""
    return None if argument is None else argument == "on"


def routing_audit(wanted: bool | None) -> dict[str, bool]:
    """What an audit entry records of the choice."""
    return {} if wanted is None else {"use_model_routing": wanted}


def routing_enabled() -> bool:
    """The request's choice if one was made, else the server's default: ``MODEL_ROUTING`` when set,
    else ``enabled`` in routing.yaml."""
    chosen = _choice.get()
    if chosen is not None:
        return chosen
    wanted = get_settings().model_routing
    return load_routing_config().enabled if wanted is None else wanted


def apply_tier(settings: TaskConfig, tier: Tier | None) -> TaskConfig:
    """``settings`` with the tier's model and options; unchanged with no tier, or with a provider
    that routing.yaml does not list."""
    if tier is None:
        return settings
    chosen = load_routing_config().tiers.get(settings.provider, {}).get(tier)
    if chosen is None:
        return settings
    return settings.model_copy(
        update={"model": chosen.model, "options": {**settings.options, **chosen.options}}
    )


@dataclass(frozen=True)
class Choice:
    tier: Tier
    reason: Literal["chosen", "not_light", "failed"]
    light_probability: float | None
    seconds: float


def question_state(question: str, earlier: str) -> str:
    # Only the last exchange: enough to read a follow-up, and no more of the conversation is sent.
    start = earlier.rfind("\nuser: ")
    last = earlier[start + 1 :] if start >= 0 else earlier
    before = f"Earlier exchange:\n{last}\n\n" if last.strip() else ""
    return f"{before}Request:\n{question}"


def route_question(
    question: str,
    earlier: str = "",
    *,
    use: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Choice:
    """Ask the decision model which tier should answer. Blocking: from async code, run it in a
    thread. ``use`` names a decider option other than the configured one (evaluation)."""
    config = load_routing_config()
    assistants = config.assistants
    name = use or config.decider.use
    started = time.perf_counter()
    probability: float | None = None
    try:
        option = config.decider.options[name]
        key: str | None = None
        if option.key_env:
            load_provider_env()
            key = os.environ.get(option.key_env, "").strip() or None
        answers, _ = ask(
            url=option.url,
            model=option.model,
            key=key,
            state=question_state(question, earlier),
            questions={"size": _size_question(assistants.instructions, assistants.criteria)},
            timeout=config.decider.timeout_seconds,
            transport=transport,
        )
        probability = float(answers["size"]["probabilities"][LIGHT])
    except (DeciderError, KeyError, TypeError, ValueError) as exc:
        logger.warning("model routing failed decider=%s: %s", name, type(exc).__name__)
        choice = Choice(assistants.fallback_tier, "failed", None, time.perf_counter() - started)
    else:
        light = probability >= assistants.light_min_probability
        choice = Choice(
            LIGHT if light else assistants.fallback_tier,
            "chosen" if light else "not_light",
            probability,
            time.perf_counter() - started,
        )
    logger.info(
        "model routing %s",
        json.dumps(
            {
                "decider": name,
                "tier": choice.tier,
                "reason": choice.reason,
                "light_probability": choice.light_probability,
                "ms": round(choice.seconds * 1000),
            },
            sort_keys=True,
        ),
    )
    return choice


def _size_question(instructions: str, criteria: Mapping[Tier, str]) -> dict[str, Any]:
    return {"type": "choice", "instructions": instructions, "criteria": dict(criteria)}
