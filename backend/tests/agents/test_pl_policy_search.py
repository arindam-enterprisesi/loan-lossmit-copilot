"""How the personal loan agents search their policy library (hybrid, small graph, in memory)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.agents.common.findings import CodedFinding
from app.agents.personal_banking.case import policy_store, prepare_policy_store, with_checks_task
from app.db.enums import ReviewPriority
from app.llm.checks import decision_words
from app.rag.config import get_personal_loan_search, get_rag_config, personal_loan_rag_config
from app.rag.store import get_rag_store
from app.services.report_writer import FindingDraft
from tests.rag.fakes import FakeEmbeddings, meaning_gateway


@pytest.fixture(autouse=True)
def fresh_store() -> Iterator[None]:
    """A store a test attaches a meaning index to must not reach the next test."""
    policy_store.cache_clear()
    yield
    policy_store.cache_clear()


def test_the_library_has_its_own_small_graph_settings_and_the_rest_from_rag_yaml() -> None:
    own, base, used = get_personal_loan_search(), get_rag_config(), policy_store().config
    assert (used.expand_limit, used.max_hops) == (own.expand_limit, own.max_hops)
    assert own.label == "illustrative" and own.source
    assert (own.max_hops, own.expand_limit) == (2, 3)
    for field in ("retrieval", "top_k", "min_similarity", "min_coverage", "rrf_k"):
        assert getattr(used, field) == getattr(base, field)
    assert personal_loan_rag_config().max_hops == own.max_hops
    assert get_rag_store().config.max_hops == base.max_hops  # the mortgage store is unchanged


def test_a_parameter_passage_says_what_the_value_means_in_words() -> None:
    store = policy_store()
    age = store.raw("bb-addendum.BB-02")
    residual = store.raw("bb-addendum.BB-08")
    assert age is not None and residual is not None
    assert age.heading == "age min"
    assert "An applicant must be at least 18 years old" in age.text
    assert "left after debts and living costs" in residual.text
    assert "(age min: 18 years" in age.text  # the original line is kept beside it
    rates = store.raw("bb-rates.rate-sheet")
    assert rates is not None and "The yearly interest rate for low risk is" in rates.text


async def test_the_library_gets_search_by_meaning_without_touching_the_database() -> None:
    fake = FakeEmbeddings({"retire": 0.9})
    state = await prepare_policy_store(meaning_gateway(fake))
    store = policy_store()
    assert state == "ready"
    assert store.meaning is not None
    found = await store.retrieve("close to retirement", "guidelines", 3)
    assert found.record.mode == "hybrid"
    assert found.hits
    assert fake.documents  # passages were embedded, through the gateway
    # the mortgage store never got a meaning index from this
    assert get_rag_store().meaning is None or get_rag_store().meaning is not store.meaning


async def test_a_second_call_does_not_embed_again() -> None:
    fake = FakeEmbeddings()
    gateway = meaning_gateway(fake)
    assert await prepare_policy_store(gateway) == "ready"
    calls = fake.calls
    assert await prepare_policy_store(gateway) == "ready"
    assert fake.calls == calls


async def test_a_failing_embeddings_service_leaves_keyword_search() -> None:
    fake = FakeEmbeddings()
    fake.fail = RuntimeError("boom")
    assert await prepare_policy_store(meaning_gateway(fake)) == "failed"
    found = await policy_store().retrieve("sanctions AML politically exposed", "guidelines", 3)
    assert found.record.mode == "keyword_only"
    assert any(h.passage.id == "cbb-aml-cft.pep" for h in found.hits)


async def test_the_library_stays_keyword_only_when_rag_yaml_says_lexical() -> None:
    store = policy_store()
    store.config = store.config.model_copy(update={"retrieval": "lexical"})
    assert await prepare_policy_store(meaning_gateway(FakeEmbeddings())) == "disabled"
    assert store.meaning is None


# --- the lookup for checks a person has not recorded yet -----------------------------------------


def _finding(fid: str, code: str) -> CodedFinding:
    draft = FindingDraft(ReviewPriority.ATTENTION, "t", "d", [])
    return CodedFinding(fid, code, draft, code)


FINDINGS = [
    _finding("F1", "R-DSR"),
    _finding("F4", "check.employer"),
    _finding("F5", "check.sanctions_aml"),
    _finding("F6", "check.existing_exposure"),
]


def test_every_unrecorded_check_gets_a_policy_lookup_when_the_supervisor_skips_them() -> None:
    plan = [{"findings": ["F1"], "agent": "guideline_researcher", "ask": "the ratio"}]
    tasks, added = with_checks_task(plan, FINDINGS)
    assert added == ["F4", "F5", "F6"]
    assert tasks[:1] == plan
    assert len(tasks) == 2
    assert tasks[1]["agent"] == "guideline_researcher"
    ask = tasks[1]["ask"]
    assert "politically exposed persons" in ask and "employer verification" in ask
    assert decision_words(ask) == []


def test_only_the_checks_no_policy_task_covers_are_added() -> None:
    plan = [
        {"findings": ["F4"], "agent": "guideline_researcher", "ask": "employer"},
        {"findings": ["F5", "F6"], "agent": "whatif_analyst", "ask": "what if"},  # not a lookup
    ]
    tasks, added = with_checks_task(plan, FINDINGS)
    assert added == ["F5", "F6"]
    assert tasks[-1]["findings"] == ["F5", "F6"]


def test_nothing_is_added_when_every_check_is_covered_or_none_is_pending() -> None:
    covered = [{"findings": ["F4", "F5", "F6"], "agent": "guideline_researcher", "ask": "x"}]
    assert with_checks_task(covered, FINDINGS) == (covered, [])
    assert with_checks_task([], [_finding("F1", "R-DSR")]) == ([], [])


def test_the_added_lookup_may_pass_the_usual_task_limit() -> None:
    full = [{"findings": ["F1"], "agent": "whatif_analyst", "ask": str(n)} for n in range(4)]
    tasks, added = with_checks_task(full, FINDINGS)
    assert len(tasks) == 5 and added
