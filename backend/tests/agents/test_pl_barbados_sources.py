"""The Barbados rules in the personal loan agents' policy library.

The summaries sit in ``config/credit_policy/barbados``. They are short paraphrases labelled
illustrative, read by the personal loan agents only, and free of decision words (CLAUDE.md rules
3 and 4).
"""

from __future__ import annotations

import pytest

from app.agents.personal_banking.case import BARBADOS_DIR, barbados_sources, policy_store
from app.llm.checks import decision_words
from app.rag.sources import load_all
from app.rag.store import get_rag_store

EXPECTED = {
    "cbb-aml-cft",
    "cbb-market-conduct",
    "fair-credit-reporting",
    "data-protection",
    "cbb-credit-risk",
}
BILLS = {"fair-credit-reporting", "data-protection"}


def test_every_barbados_summary_loads_and_is_labelled_illustrative() -> None:
    loaded = barbados_sources()
    assert {s.id for s, _ in loaded} == EXPECTED
    for source, passages in loaded:
        assert source.label == "illustrative"
        assert source.url and source.version and source.notice
        assert passages


def test_a_summary_taken_from_a_bill_says_so_and_says_to_check_the_act() -> None:
    for source, _ in barbados_sources():
        if source.id in BILLS:
            assert source.notice is not None
            assert "Bill" in source.notice
            assert "enacted Act" in source.notice


def test_no_summary_uses_a_decision_word() -> None:
    for _, passages in barbados_sources():
        for p in passages:
            assert decision_words(f"{p.heading} {p.text}") == [], p.id


def test_the_library_holds_the_summaries_beside_the_credit_policy() -> None:
    store = policy_store()
    ids = {s.id for s in store.source_info()}
    assert ids >= EXPECTED
    assert ids >= {"cp-v09", "bb-addendum", "bb-rates"}


@pytest.mark.parametrize(
    ("question", "passage"),
    [
        (
            "how soon is the borrower told in writing of an adverse action from a credit report",
            "fair-credit-reporting.adverse-action",
        ),
        ("politically exposed person source of wealth", "cbb-aml-cft.pep"),
        ("how long are identity records kept", "cbb-aml-cft.records"),
        (
            "notice and consent to share credit information with a bureau",
            "fair-credit-reporting.consent",
        ),
        ("decision based solely on automated processing", "data-protection.automated-decisions"),
        ("complaints acknowledged business days", "cbb-market-conduct.complaints"),
    ],
)
def test_a_question_finds_its_barbados_passage(question: str, passage: str) -> None:
    ids = [h.passage.id for h in policy_store().search(question, "guidelines")]
    assert passage in ids


def test_the_barbados_summaries_are_not_in_the_mortgage_library() -> None:
    mortgage = get_rag_store()
    for source_id in EXPECTED:
        assert source_id not in {s.id for s in mortgage.source_info()}
    sources, _ = load_all()
    assert not EXPECTED & set(sources)
    assert BARBADOS_DIR.is_dir()


def test_short_links_between_summaries_point_at_loaded_passages() -> None:
    store = policy_store()
    for source, passages in barbados_sources():
        for p in passages:
            for target in p.refers_to:
                full = target if "." in target else f"{source.id}.{target}"
                assert store.passage(full) is not None, (p.id, target)
