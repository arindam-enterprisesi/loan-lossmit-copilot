"""A failed preparation is tried again by a later search, after the retry interval, without a
restart and without making that search wait.
"""

from __future__ import annotations

import asyncio

from app.rag.meaning import MeaningIndex
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

QUESTION = "How is overtime income evaluated?"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def failed_index() -> tuple[RagStore, MeaningIndex, FakeEmbeddings, Clock]:
    base = build_store()
    store = build_store(config=base.config.model_copy(update={"retrieval": "hybrid"}))
    fake, clock = FakeEmbeddings({"": 0.9}), Clock()
    index = MeaningIndex(store, meaning_gateway(fake), MemoryVectorRepository(), clock)
    store.meaning = index
    fake.fail = ConnectionError("service down")
    assert await index.prepare() == "failed"
    fake.fail = None
    return store, index, fake, clock


async def test_no_new_attempt_before_the_interval_has_passed() -> None:
    store, index, fake, clock = await failed_index()
    clock.now += store.config.retry_after_seconds - 1
    found = await store.retrieve(QUESTION)
    assert found.record.reason == "service_error"
    assert index.task is None and fake.calls == 1


async def test_after_the_interval_one_search_starts_an_attempt_without_waiting_for_it() -> None:
    store, index, fake, clock = await failed_index()
    fake.delay = 0.1
    clock.now += store.config.retry_after_seconds
    found = await store.retrieve(QUESTION)
    assert found.hits == store.search(QUESTION)
    assert (found.record.mode, found.record.reason) == ("keyword_only", "service_error")
    assert index.state == "preparing" and index.task is not None and not index.task.done()
    assert await index.task == "ready"
    fake.delay = 0
    assert (await store.retrieve(QUESTION)).record.mode == "hybrid"


async def test_searches_at_the_same_time_start_one_attempt() -> None:
    store, index, fake, clock = await failed_index()
    fake.delay = 0.1
    clock.now += store.config.retry_after_seconds
    await asyncio.gather(*(store.retrieve(QUESTION) for _ in range(5)))
    assert index.task is not None
    await index.task
    assert fake.calls == 2  # the failed attempt and one new one
