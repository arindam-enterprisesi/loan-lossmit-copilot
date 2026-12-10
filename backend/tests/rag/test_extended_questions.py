"""The questions added with the servicing and underwriting passages (A3.6)."""

from __future__ import annotations

import pytest

from app.rag.evaluate import ALIAS_QUESTIONS, EXTENDED_QUESTIONS, LINKED_QUESTIONS
from app.rag.store import get_rag_store

STORE = get_rag_store()


def found(question: str, source_set: str) -> list[str]:
    return [h.passage.id for h in STORE.search(question, source_set)]


def test_every_expected_passage_exists() -> None:
    for q in (*EXTENDED_QUESTIONS, *LINKED_QUESTIONS, *ALIAS_QUESTIONS):
        assert all(STORE.passage(e) is not None for e in q.expected), q.question


@pytest.mark.parametrize("q", EXTENDED_QUESTIONS, ids=lambda q: q.question[:40])
def test_a_plain_question_finds_its_passage(q) -> None:  # type: ignore[no-untyped-def]
    assert set(q.expected) <= set(found(q.question, q.source_set))


def test_the_corpus_numbers_match_the_checked_pages() -> None:
    """Figures copied from the Servicing Guide pages read on 2026-12-10."""
    text = {p: STORE.passage(p).text for p in ("fnma-svc.D2-3.2-01", "fnma-svc.D2-3.2-04")}  # type: ignore[union-attr]
    assert "at most 3 months" in text["fnma-svc.D2-3.2-01"]
    assert "36 months" in text["fnma-svc.D2-3.2-01"]
    assert "at most 6 months of past-due" in text["fnma-svc.D2-3.2-04"]
