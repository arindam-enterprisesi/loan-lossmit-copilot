"""Whenever search by meaning cannot be used, the results are exactly keyword search's, the record
says why and nothing is raised (user story 4). The embedding provider is a fake.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from decimal import Decimal
from typing import Any

import pytest

from app import main
from app.llm.config import LLMConfig
from app.rag import meaning
from app.rag.evaluate import QUESTIONS
from app.rag.meaning import MeaningIndex

# Imported by name so the startup fixture in tests/conftest.py does not replace it here.
from app.rag.meaning import enable_meaning_search as real_enable_meaning_search
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository, Part
from tests.rag.fakes import FakeEmbeddings, embedding_config, meaning_gateway

QUESTION = "How is overtime income evaluated?"
PASSAGE_TEXT = "overtime"


def make_store(**settings: Any) -> RagStore:
    base = build_store()
    config = base.config.model_copy(update={"retrieval": "hybrid", **settings})
    return build_store(config=config)


async def ready(
    store: RagStore, fake: FakeEmbeddings, config: Callable[[], LLMConfig] | None = None
) -> MeaningIndex:
    gateway = meaning_gateway(fake, config=config)
    assert await meaning.prepare(store, gateway, MemoryVectorRepository()) == "ready"
    index = store.meaning
    assert isinstance(index, MeaningIndex)
    return index


async def assert_keyword_results(store: RagStore, reason: str, question: str = QUESTION) -> None:
    found = await store.retrieve(question)
    assert found.hits == store.search(question)
    assert (found.record.mode, found.record.reason) == ("keyword_only", reason)
    assert found.record.model is None


async def settle(store: RagStore) -> None:
    """Let a preparation running in the background finish, so no task outlives its test."""
    index = store.meaning
    if isinstance(index, MeaningIndex) and index.task is not None:
        with suppress(asyncio.CancelledError):
            await index.task


async def test_switched_off_in_the_settings() -> None:
    await assert_keyword_results(make_store(retrieval="lexical"), "disabled")


async def test_never_prepared() -> None:
    await assert_keyword_results(make_store(), "not_prepared")


async def test_still_preparing() -> None:
    store, fake = make_store(), FakeEmbeddings()
    fake.delay = 0.2
    index = MeaningIndex(store, meaning_gateway(fake), MemoryVectorRepository())
    store.meaning = index
    index.start()
    await assert_keyword_results(store, "preparing")
    await settle(store)


@pytest.mark.parametrize("question", [q.question for q in QUESTIONS])
async def test_the_provider_fails_on_a_question(
    question: str, caplog: pytest.LogCaptureFixture
) -> None:
    store, fake = make_store(), FakeEmbeddings({"": 0.9})
    await ready(store, fake)
    fake.fail = RuntimeError(f"could not embed: {question}")
    with caplog.at_level(logging.DEBUG):
        found = await store.retrieve(question)
    assert found.hits == store.search(question)
    assert (found.record.mode, found.record.reason) == ("keyword_only", "service_error")
    assert question not in caplog.text


async def test_a_question_that_takes_too_long(caplog: pytest.LogCaptureFixture) -> None:
    store, fake = make_store(query_timeout_seconds=Decimal("0.05")), FakeEmbeddings({"": 0.9})
    await ready(store, fake)
    fake.delay = 1.0
    with caplog.at_level(logging.DEBUG):
        await assert_keyword_results(store, "timeout")
    assert QUESTION not in caplog.text


async def test_a_preparation_that_takes_too_long() -> None:
    store, fake = make_store(prepare_timeout_seconds=0.05), FakeEmbeddings()
    fake.delay = 1.0
    state = await meaning.prepare(store, meaning_gateway(fake), MemoryVectorRepository())
    assert state == "failed"
    await assert_keyword_results(store, "timeout")
    await settle(store)


class LosesOnePassage(MemoryVectorRepository):
    async def sync(
        self,
        parts: Sequence[Part],
        model: str,
        embed: Callable[[list[str]], Awaitable[list[list[float]]]],
    ) -> dict[tuple[str, int], list[float]]:
        vectors = await super().sync(parts, model, embed)
        vectors.pop(parts[0].key)
        return vectors


async def test_one_passage_without_a_vector_means_none_are_used(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store, fake = make_store(), FakeEmbeddings({"": 0.9})
    with caplog.at_level(logging.DEBUG):
        state = await meaning.prepare(store, meaning_gateway(fake), LosesOnePassage())
        assert state == "failed"
        await assert_keyword_results(store, "service_error")
    assert PASSAGE_TEXT not in caplog.text.lower()
    await settle(store)


async def test_a_changed_model_is_not_compared_with_old_vectors() -> None:
    store, fake = make_store(), FakeEmbeddings({"": 0.9})
    current = [embedding_config()]
    index = await ready(store, fake, lambda: current[0])
    current[0] = embedding_config(model="fake-embed-2")
    await assert_keyword_results(store, "model_mismatch")
    assert fake.queries == []
    await settle(store)  # the search started a new preparation with the new model
    assert index.model == "fake:fake-embed-2"
    assert (await store.retrieve(QUESTION)).record.mode == "hybrid"


async def test_another_vector_size_is_refused() -> None:
    store, fake = make_store(), FakeEmbeddings(dimension=8)
    gateway = meaning_gateway(fake, config=embedding_config(dimensions=8))
    assert await meaning.prepare(store, gateway, MemoryVectorRepository()) == "failed"
    assert fake.calls == 0  # nothing is embedded that could not be stored
    await assert_keyword_results(store, "model_mismatch")
    await settle(store)


async def test_startup_with_the_embedding_service_down() -> None:
    store, fake = make_store(), FakeEmbeddings()
    fake.fail = ConnectionError("service down")
    real_enable_meaning_search(store, meaning_gateway(fake), MemoryVectorRepository())
    await settle(store)
    index = store.meaning
    assert isinstance(index, MeaningIndex) and index.state == "failed"
    await assert_keyword_results(store, "service_error")


async def test_the_application_starts_when_meaning_search_cannot_be_set_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = make_store()

    def no_gateway() -> None:
        raise RuntimeError("no gateway")

    async def quiet() -> None:
        return None

    monkeypatch.setattr(meaning, "enable_meaning_search", real_enable_meaning_search)
    monkeypatch.setattr(meaning, "get_rag_config", lambda: store.config)
    monkeypatch.setattr(meaning, "get_rag_store", lambda: store)
    monkeypatch.setattr(meaning, "get_gateway", no_gateway)
    monkeypatch.setattr(main, "log_startup_check", quiet)  # no SAP or database calls here
    monkeypatch.setattr(main, "log_rls_status", quiet)

    async with main.lifespan(main.app):
        await assert_keyword_results(store, "not_prepared")
