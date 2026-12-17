"""Fixtures shared by every test folder."""

from __future__ import annotations

import os

# No test may call a real model. Tests that want the real classify task pass their own gateway.
os.environ.setdefault("PIPELINE_LLM", "fake")
# Nor does any test need the tesseract program: OCR tests build the adapter themselves.
os.environ.setdefault("OCR_ENGINE", "none")
# Model routing is off unless a test turns it on, whatever the developer's .env says.
os.environ["MODEL_ROUTING"] = "false"
os.environ["DOCUMENT_READER"] = "claude"
# No test sends a trace to LangSmith, even when the developer's .env turns tracing on. Plain
# assignment, not setdefault: a value already in the shell must not switch it on either.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import contextlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def no_meaning_search_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may call a provider when the app or the worker starts. A test of the function itself
    imports it by name."""
    monkeypatch.setattr("app.rag.meaning.enable_meaning_search", lambda *args, **kwargs: None)


@pytest.fixture(autouse=True)
def search_without_alias_or_graph_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests are about how passages are ranked and found. The alias rewrite and the linked
    passages added after ranking (guideline-graph-rag) are off for them, so a result is exactly the
    ranking; tests of those two steps build their own store with the settings on."""
    from app.rag.config import get_rag_config
    from app.rag.store import get_rag_store

    off = get_rag_config().model_copy(update={"alias_expand": False, "graph_expand": False})
    monkeypatch.setattr("app.rag.store.get_rag_config", lambda: off)
    monkeypatch.setattr(get_rag_store(), "config", off)


Scored = list[tuple[str, dict[str, float]]]


@pytest.fixture
def scored(monkeypatch: pytest.MonkeyPatch) -> Scored:
    """The scores each unit of work would send to LangSmith, as (work name, scores)."""
    from app.llm import tracing

    seen: Scored = []

    class Work:
        def __init__(self, name: str) -> None:
            self.name = name

        def score(self, scores: Mapping[str, float]) -> None:
            seen.append((self.name, dict(scores)))

    @contextlib.contextmanager
    def work_span(name: str, *, metadata: dict[str, Any]) -> Iterator[Work]:
        yield Work(name)

    monkeypatch.setattr(tracing, "work_span", work_span)
    return seen


@dataclass(frozen=True)
class Rendered:
    out: Path
    manifest: dict[str, Any]

    def path(self, relative: str) -> Path:
        return self.out / relative

    def entry(self, relative: str) -> dict[str, Any]:
        return next(f for f in self.manifest["files"] if f["path"] == relative)

    def read(self, relative: str) -> bytes:
        return self.path(relative).read_bytes()


@pytest.fixture(scope="session")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> Rendered:
    """Every document and the broken set, rendered once for the whole test session."""
    # helpers puts data/ on sys.path so the generator (outside the backend package) imports.
    from tests.data import helpers  # noqa: F401, I001

    from synthetic.generate import generate

    out = tmp_path_factory.mktemp("synthetic")
    return Rendered(out, generate(out))
