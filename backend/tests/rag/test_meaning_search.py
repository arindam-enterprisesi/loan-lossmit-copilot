"""Search by meaning beside keyword search (user story 1). The embedding provider is a fake."""

from __future__ import annotations

import json
from collections.abc import Mapping

import pytest

from app.llm.types import AdapterResponse
from app.rag import meaning
from app.rag.answer import ask
from app.rag.config import get_rag_config

# Imported by name so the startup fixture in tests/conftest.py does not replace it here.
from app.rag.meaning import enable_meaning_search
from app.rag.store import RagStore, build_store
from app.rag.vectors import MemoryVectorRepository
from tests.llm.fakes import FakeAdapter
from tests.rag.fakes import FakeEmbeddings, lexical_store, meaning_gateway

QUESTION = "How old can a paycheck slip be?"
PAY_STUB = "fnma-sg.B3-3.1-02"
PAY_STUB_TEXT = "| B3-3.1-02 "  # only in that passage's embedded text


def titled_store() -> RagStore:
    """The fake embeddings key on a passage's whole embedded text, so these tests embed it whole.

    (The shipped setting is "sentences": one vector per sentence.)
    """
    base = get_rag_config()
    off = {"alias_expand": False, "graph_expand": False}
    return build_store(config=base.model_copy(update={"passage_text": "titled", **off}))


async def meaning_store(similarities: Mapping[str, float]) -> tuple[RagStore, FakeEmbeddings]:
    store = titled_store()
    fake = FakeEmbeddings(similarities)
    state = await meaning.prepare(store, meaning_gateway(fake), MemoryVectorRepository())
    assert state == "ready"
    return store, fake


async def test_a_reworded_question_is_found_by_meaning() -> None:
    store, _ = await meaning_store({PAY_STUB_TEXT: 0.5})
    assert store.search(QUESTION) == []
    found = await store.retrieve(QUESTION)
    assert [h.passage.id for h in found.hits] == [PAY_STUB]
    hit = found.hits[0]
    assert hit.found_by == ("meaning",) and hit.score == 0
    assert hit.similarity == pytest.approx(0.5)
    record = found.record
    assert (record.mode, record.reason, record.model) == ("hybrid", None, "fake:fake-embed")
    assert record.settings_version == store.config.version
    assert [p["passage_id"] for p in record.passages] == [PAY_STUB]


async def test_below_the_cut_off_nothing_is_found() -> None:
    cut_off = float(titled_store().config.min_similarity)
    store, _ = await meaning_store({PAY_STUB_TEXT: cut_off - 0.01})
    found = await store.retrieve(QUESTION)
    assert found.hits == [] and found.record.passages == []
    assert found.record.mode == "hybrid"


async def test_only_the_chosen_source_set_is_returned() -> None:
    title = titled_store().source("reg-x-1024-41").title
    store, _ = await meaning_store({title: 0.6, PAY_STUB_TEXT: 0.5})
    regulation = await store.retrieve(QUESTION, "regulation_x")
    assert regulation.hits and all(h.source.id == "reg-x-1024-41" for h in regulation.hits)
    guides = await store.retrieve(QUESTION, "guidelines")
    assert [h.passage.id for h in guides.hits] == [PAY_STUB]


async def test_a_store_without_meaning_search_returns_keyword_results() -> None:
    store = lexical_store()
    question = "How is overtime income evaluated?"
    found = await store.retrieve(question)
    assert found.hits == store.search(question)
    assert (found.record.mode, found.record.reason) == ("keyword_only", "disabled")
    assert found.record.model is None


async def test_the_answer_cites_a_passage_found_by_meaning() -> None:
    store, fake = await meaning_store({PAY_STUB_TEXT: 0.5})
    reply = {
        "status": "answered",
        "sentences": [{"text": "A pay stub must be recent.", "citations": [1], "quote": None}],
        "comparison": None,
        "facts_to_check": [],
    }
    adapter = FakeAdapter(
        [AdapterResponse(text=json.dumps(reply), input_tokens=1, output_tokens=1)]
    )
    answer = await ask(
        QUESTION, store=store, gateway=meaning_gateway(fake, adapters={"fake": adapter})
    )
    assert answer.status == "answered"
    assert [c["passage_id"] for c in answer.citations] == [PAY_STUB]
    assert answer.retrieved[0]["found_by"] == ["meaning"]
    assert answer.retrieved[0]["similarity"] == pytest.approx(0.5)
    assert answer.retrieved[0]["fused"] > 0
    assert answer.search is not None and answer.search["mode"] == "hybrid"
    assert answer.search["passages"][0]["passage_id"] == PAY_STUB
    assert "search" not in answer.public()


async def test_with_nothing_found_no_answer_is_written() -> None:
    store, fake = await meaning_store({})
    adapter = FakeAdapter([])
    answer = await ask(
        QUESTION, store=store, gateway=meaning_gateway(fake, adapters={"fake": adapter})
    )
    assert answer.status == "no_support" and adapter.requests == []


async def test_case_facts_are_never_embedded() -> None:
    store, fake = await meaning_store({})
    fact = "Missing: the August 2026 bank statement"
    await ask(QUESTION, store=store, case_facts=[fact], gateway=meaning_gateway(fake))
    assert fake.queries == [QUESTION]
    assert not any(fact in text for text in fake.documents)


async def test_meaning_search_is_switched_on_only_for_hybrid_retrieval() -> None:
    fake = FakeEmbeddings()
    lexical = lexical_store()
    enable_meaning_search(lexical, meaning_gateway(fake), MemoryVectorRepository())
    assert lexical.meaning is None and fake.calls == 0

    config = lexical.config.model_copy(update={"retrieval": "hybrid"})
    hybrid = build_store(config=config)
    enable_meaning_search(hybrid, meaning_gateway(fake), MemoryVectorRepository())
    assert isinstance(hybrid.meaning, meaning.MeaningIndex)
    assert hybrid.meaning.task is not None
    await hybrid.meaning.task
    assert hybrid.meaning.state == "ready"
