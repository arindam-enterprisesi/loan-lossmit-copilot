"""LangSmith tracing for model calls.

Off unless ``LANGSMITH_TRACING`` is true. Where the traces go is set by environment variables only
(``LANGSMITH_API_KEY``, ``LANGSMITH_ENDPOINT``, ``LANGSMITH_AGENT_ID``,
``LANGSMITH_AGENT_ENVIRONMENT``), read from the repo's ``.env`` by ``app.llm.env``. Nothing here
holds a key, and no log line carries a value.

Three layers, each instrumented once:

- LangChain adapters and the LangGraph graphs trace themselves once tracing is on.
- The Anthropic and Bedrock adapters use the Anthropic SDK directly, so their client is wrapped
  (``wrap_client``) and each provider call becomes a child run.
- ``span`` wraps one gateway call (``run`` or ``step``) so a task shows as one named step with its
  prompt id, its result and its token counts.

A unit of work (one report, draft, chat answer or lab job) is wrapped in ``work_span``, and what
the code checks found is attached to that trace as numeric feedback. Online charts and alerts read
those scores.

Traces carry the prompts and answers. For anything that must not leave the machine, set
``LANGSMITH_HIDE_INPUTS=true`` and ``LANGSMITH_HIDE_OUTPUTS=true`` (the SDK then sends structure,
names and token counts only) or leave ``LANGSMITH_TRACING`` off.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator, Mapping
from typing import Any

from app.llm.env import load_provider_env

logger = logging.getLogger(__name__)

_TRUE = {"1", "true", "yes", "on"}
_TRACING_FLAGS = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2")
# With an agent ID the destination is the agent and its environment. A project name left in the
# environment would point traces somewhere else, so it is removed (names only are logged).
_LEGACY_DESTINATIONS = ("LANGSMITH_PROJECT", "LANGCHAIN_PROJECT", "LANGCHAIN_SESSION")
_REQUIRED = ("LANGSMITH_API_KEY", "LANGSMITH_AGENT_ID", "LANGSMITH_AGENT_ENVIRONMENT")


class _NoSpan:
    """What ``span`` yields while tracing is off."""

    def end(self, **_: Any) -> None:
        return None


_NO_SPAN = _NoSpan()


class Work:
    """One unit of work being traced. ``score`` attaches numbers to its trace."""

    def __init__(self, run: Any = None) -> None:
        self._run = run

    def score(self, scores: Mapping[str, float]) -> None:
        """Send each score as feedback. Numbers only, never text. Does nothing while tracing is
        off, and a failure to send never reaches the work being scored."""
        if self._run is None:
            return
        try:
            for key, value in scores.items():
                self._run.client.create_feedback(
                    run_id=self._run.id,
                    trace_id=self._run.trace_id,
                    key=key,
                    score=value,
                    address=self._run.address,
                )
        except Exception as exc:
            logger.warning("LangSmith score not sent: %s", type(exc).__name__)


def tracing_enabled() -> bool:
    return any(os.environ.get(name, "").strip().lower() in _TRUE for name in _TRACING_FLAGS)


def _forget_cached_env() -> None:
    """The SDK caches the variables it has read; clear that after this module changes them."""
    from langsmith import utils

    utils.get_env_var.cache_clear()  # type: ignore[attr-defined]


def configure_tracing() -> bool:
    """Load ``.env``, drop destinations that conflict with the agent ID; say if tracing is on.

    Call once when the API or a worker starts, before the first model call, so the SDK reads the
    settings from the first run onward. Never raises: tracing must not stop the application.
    """
    try:
        load_provider_env()
        if not tracing_enabled():
            return False
        if os.environ.get("LANGSMITH_AGENT_ID"):
            for name in _LEGACY_DESTINATIONS:
                if os.environ.pop(name, None) is not None:
                    logger.warning("%s removed: it conflicts with LANGSMITH_AGENT_ID", name)
        _forget_cached_env()
        missing = [name for name in _REQUIRED if not os.environ.get(name, "").strip()]
        if missing:
            logger.warning("LangSmith tracing is on but %s not set", ", ".join(missing))
        else:
            logger.info(
                "LangSmith tracing on (agent %s, environment %s)",
                os.environ["LANGSMITH_AGENT_ID"],
                os.environ["LANGSMITH_AGENT_ENVIRONMENT"],
            )
        return True
    except Exception as exc:
        logger.warning("LangSmith tracing setup failed: %s", type(exc).__name__)
        return False


def wrap_client(client: Any) -> Any:
    """The Anthropic-style client with its calls traced; the client itself while tracing is off."""
    if not tracing_enabled():
        return client
    from langsmith.wrappers import wrap_anthropic

    return wrap_anthropic(client, chat_name="llm.provider_call")


def span(
    name: str, *, inputs: dict[str, Any], metadata: dict[str, Any]
) -> contextlib.AbstractContextManager[Any]:
    """One traced step. Use ``with span(...) as run: ...; run.end(outputs={...})``.

    While tracing is off this does nothing and ``run.end`` is a no-op. An exception raised inside
    is recorded on the run and then propagates.
    """
    if not tracing_enabled():
        return contextlib.nullcontext(_NO_SPAN)
    import langsmith as ls

    return ls.trace(
        name=name, run_type="chain", inputs=inputs, metadata=metadata, tags=["mortgage"]
    )


@contextlib.contextmanager
def work_span(name: str, *, metadata: dict[str, Any]) -> Iterator[Work]:
    """One trace for a whole unit of work; the model calls inside it become its child runs.
    ``metadata`` holds IDs only. Off, or inside ``untraced()``, nothing is sent."""
    if not tracing_enabled():
        yield Work()
        return
    import langsmith as ls

    if ls.get_tracing_context().get("enabled") is False:
        yield Work()
        return
    with ls.trace(
        name=name, run_type="chain", inputs={}, metadata=metadata, tags=["mortgage", "work"]
    ) as run:
        yield Work(run)


def untraced() -> contextlib.AbstractContextManager[Any]:
    """Nothing inside is sent to LangSmith, whatever the environment says. For prompts that hold
    data which must not leave: ``with untraced(): ...``."""
    if not tracing_enabled():
        return contextlib.nullcontext()
    import langsmith as ls

    return ls.tracing_context(enabled=False)
