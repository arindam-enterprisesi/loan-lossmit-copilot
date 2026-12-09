"""After a restart the passages are already stored, so preparation embeds nothing and the
connection to the embedding service is not yet open. The first question must not pay for opening it.
"""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal
from typing import Any

import pytest

from app.rag import meaning
from app.rag.meaning import MeaningIndex
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

QUESTION = "How is overtime income evaluated?"


class ColdStart(FakeEmbeddings):
    """A new connection: its first call is much slower than the rest."""

    async def _call(self) -> None:
        if self.calls == 0:
            await asyncio.sleep(0.2)
        await super()._call()


def make_store(**settings: Any) -> RagStore:
    base = build_store()
    update = {"retrieval": "hybrid", "query_timeout_seconds": Decimal("0.05"), **settings}
    return build_store(config=base.config.model_copy(update=update))


async def stored_vectors() -> MemoryVectorRepository:
    """What an earlier start of the app left behind."""
    repository = MemoryVectorRepository()
    gateway = meaning_gateway(FakeEmbeddings())
    assert await meaning.prepare(make_store(), gateway, repository) == "ready"
    return repository


async def restart(fake: FakeEmbeddings, **settings: Any) -> RagStore:
    repository = await stored_vectors()
    store = make_store(**settings)
    assert await meaning.prepare(store, meaning_gateway(fake), repository) == "ready"
    return store


async def test_the_first_question_after_a_restart_searches_by_meaning() -> None:
    store = await restart(ColdStart({"": 0.9}))
    found = await store.retrieve(QUESTION)
    assert (found.record.mode, found.record.reason) == ("hybrid", None)


async def test_the_warm_up_sends_one_passage_and_nothing_else() -> None:
    fake = FakeEmbeddings()
    store = await restart(fake)
    index = store.meaning
    assert isinstance(index, MeaningIndex)
    assert fake.documents == []  # no passage is prepared again
    assert fake.queries == [index.parts()[0].text]  # guideline text only (FR-012)


async def test_no_warm_up_when_passages_were_embedded() -> None:
    fake = FakeEmbeddings()
    await meaning.prepare(make_store(), meaning_gateway(fake), MemoryVectorRepository())
    assert fake.documents and fake.queries == []


async def test_a_failed_warm_up_leaves_meaning_search_ready(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeEmbeddings({"": 0.9})
    fake.fail = RuntimeError("could not embed: passage text")
    with caplog.at_level(logging.DEBUG):
        store = await restart(fake)
    assert "RuntimeError" in caplog.text and "passage text" not in caplog.text
    fake.fail = None
    assert (await store.retrieve(QUESTION)).record.mode == "hybrid"


async def test_a_warm_up_that_takes_too_long_is_given_up() -> None:
    fake = FakeEmbeddings()
    fake.delay = 1.0
    store = await restart(fake, prepare_timeout_seconds=0.05)
    index = store.meaning
    assert isinstance(index, MeaningIndex) and index.state == "ready"
