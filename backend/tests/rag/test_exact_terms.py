"""With meaning search attached, section numbers and the source's own terms are found at least as
reliably as by keyword search alone (user story 2).
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from app.rag import meaning
from app.rag.evaluate import QUESTIONS, EvalQuestion
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

ANSWERABLE = [q for q in QUESTIONS if q.expected]
SECTION_QUESTION = "What does 1024.41(b) require?"
EVERYTHING = {"": 0.9}  # every passage matches by meaning


async def meaning_store(similarities: Mapping[str, float]) -> tuple[RagStore, FakeEmbeddings]:
    store = build_store()
    fake = FakeEmbeddings(similarities)
    await meaning.prepare(store, meaning_gateway(fake), MemoryVectorRepository())
    return store, fake


async def test_a_named_section_stays_first_when_meaning_prefers_others() -> None:
    title = build_store().source("fnma-sg").title
    store, _ = await meaning_store({title: 0.9})
    found = await store.retrieve(SECTION_QUESTION)
    assert found.hits[0].passage.id == "reg-x-1024-41.b"
    assert found.hits[0].direct and "section" in found.hits[0].found_by


async def test_a_named_section_outside_the_source_set_is_not_returned() -> None:
    store, _ = await meaning_store(EVERYTHING)
    found = await store.retrieve(SECTION_QUESTION, "guidelines")
    assert found.hits and not any(h.source.id == "reg-x-1024-41" for h in found.hits)


@pytest.mark.parametrize("question", ANSWERABLE, ids=lambda q: q.question)
async def test_no_keyword_result_is_lost(question: EvalQuestion) -> None:
    store, _ = await meaning_store(EVERYTHING)
    for k in (None, 2):
        keyword = [h.passage.id for h in store.search(question.question, question.source_set, k)]
        found = await store.retrieve(question.question, question.source_set, k)
        ids = [h.passage.id for h in found.hits]
        assert set(keyword) <= set(ids)
        assert len(ids) == len(set(ids)) <= (k or store.config.top_k)
        if len(keyword) == (k or store.config.top_k):
            assert set(ids) == set(keyword)


@pytest.mark.parametrize("question", ["", "the of and what is it"])
async def test_a_question_with_no_search_words_is_not_embedded(question: str) -> None:
    store, fake = await meaning_store(EVERYTHING)
    found = await store.retrieve(question)
    assert found.hits == [] and fake.queries == []


async def test_keyword_search_says_how_each_passage_was_found() -> None:
    store = build_store()
    hits = store.search(SECTION_QUESTION)
    assert hits[0].found_by == ("section",)
    assert all(h.found_by == ("words",) for h in hits if not h.direct)
    assert all(h.similarity is None and h.fused is None for h in hits)
