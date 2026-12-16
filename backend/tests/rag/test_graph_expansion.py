"""The alias rewrite and the linked passages added after ranking (guideline-graph-rag B2 and B3)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import pytest

from app.rag.answer import format_passages
from app.rag.concepts import ConceptIndex, load_concepts
from app.rag.config import get_rag_config
from app.rag.links import Link, LinkGraph
from app.rag.sources import SOURCE_SETS, sources_dir
from app.rag.store import RagStore, build_store, get_rag_store

ON = {"alias_expand": True, "graph_expand": True, "expand_limit": 3, "max_hops": 1}


def store_with(**changes: object) -> RagStore:
    config = get_rag_config().model_copy(update={"retrieval": "lexical", **ON, **changes})
    return build_store(config=config)


def ids(retrieval) -> list[str]:  # type: ignore[no-untyped-def]
    return [h.passage.id for h in retrieval.hits]


# ---------- the alias rewrite ----------


def test_an_alias_is_replaced_by_the_phrase_the_corpus_uses() -> None:
    index = get_rag_store().concepts
    assert index is not None
    out = index.rewrite("What is DTI?")
    assert out.question == "What is debt-to-income ratio?"
    assert out.concepts == ("debt_to_income",) and out.replaced == (
        ("DTI", "debt-to-income ratio"),
    )


def test_the_longest_alias_wins_and_only_whole_words_match() -> None:
    index = get_rag_store().concepts
    assert index is not None
    assert index.rewrite("How is OT pay counted?").question == "How is overtime income counted?"
    assert index.rewrite("The DTIs and the DIL-like cases").concepts == ()  # not whole aliases
    assert index.rewrite("Nothing to change here").changed is False


async def test_what_is_dti_now_finds_the_dti_passages_without_meaning_search() -> None:
    store = store_with()
    assert store.search("What is DTI?") == []  # plain search finds nothing, as documented
    found = await store.retrieve("What is DTI?", "guidelines")
    assert {"fnma-sg.B3-6-02", "fhlmc-guide.5401.2"} <= set(ids(found))
    assert found.record.concepts == ["debt_to_income"]


async def test_a_paycheck_slip_finds_the_pay_stub_passages() -> None:
    found = await store_with().retrieve("How old can a paycheck slip be?", "guidelines")
    assert "fnma-sg.B3-3.1-02" in ids(found)


async def test_the_rewrite_can_be_switched_off() -> None:
    found = await store_with(alias_expand=False, graph_expand=False).retrieve("What is DTI?")
    assert found.hits == [] and found.record.concepts == []


# ---------- links, in memory ----------


def test_the_links_are_found_from_either_end() -> None:
    store = get_rag_store()
    graph = LinkGraph({pid: store.raw(pid) for pid in store.passage_ids()})  # type: ignore[misc]
    from_agency = {
        link.passage_id: link.relation
        for link in graph.neighbours_now(["fnma-sg.B3-3.1-01.variable"], 1)
    }
    assert from_agency["lender-overlay.LO-1"] == "overrides"  # LO-1 overrides the agency passage
    from_overlay = {
        link.passage_id: link.relation for link in graph.neighbours_now(["lender-overlay.LO-1"], 1)
    }
    assert from_overlay["fnma-sg.B3-3.1-01.variable"] == "overridden_by"


def test_a_second_hop_is_followed_only_when_asked() -> None:
    store = get_rag_store()
    graph = LinkGraph({pid: store.raw(pid) for pid in store.passage_ids()})  # type: ignore[misc]
    one = {link.passage_id for link in graph.neighbours_now(["fnma-svc.D2-3.2-01"], 1)}
    two = {link.passage_id for link in graph.neighbours_now(["fnma-svc.D2-3.2-01"], 2)}
    assert one < two and all(
        link.hops == 2
        for link in graph.neighbours_now(["fnma-svc.D2-3.2-01"], 2)
        if link.passage_id in two - one
    )


# ---------- expansion after ranking ----------


OVERTIME = "How is overtime income evaluated?"


async def test_an_overlay_that_overrides_a_hit_is_added_and_marked() -> None:
    plain = await store_with(top_k=1, graph_expand=False).retrieve(OVERTIME, "guidelines")
    found = await store_with(top_k=1).retrieve(OVERTIME, "guidelines")
    assert ids(plain) == ["fnma-sg.B3-3.1-01.variable"]
    added = [h for h in found.hits if h.found_by == ("graph",)]
    assert ids(found)[0] == ids(plain)[0] and len(found.hits) == 1 + len(added)
    assert any(h.passage.id == "lender-overlay.LO-1" and h.relation == "overrides" for h in added)
    entry = next(p for p in found.record.passages if p["passage_id"] == "lender-overlay.LO-1")
    assert entry["relation"] == "overrides" and entry["linked_from"] == ids(plain)[0]
    assert found.record.links == "memory"


async def test_a_failed_repayment_plan_reaches_the_deferral_and_the_modification() -> None:
    # one search hit only, so the answer to the question can come from the links alone
    question = "What follows a Fannie Mae repayment plan that fails?"
    without = await store_with(graph_expand=False, top_k=1).retrieve(question, "guidelines")
    with_links = await store_with(top_k=1).retrieve(question, "guidelines")
    assert "fnma-svc.D2-3.2-04" not in ids(without)
    assert {"fnma-svc.D2-3.2-04", "fnma-svc.D2-3.2-06"} <= set(ids(with_links))


async def test_a_linked_passage_outside_the_source_set_is_never_added() -> None:
    # (g) refers to (c)(1) and (h), both Regulation X: a guideline question must not pull them,
    # and a Regulation X question must not pull an agency passage.
    found = await store_with().retrieve(
        "What does the lender overlay say about overtime?", "regulation_x"
    )
    assert all(h.source.kind in SOURCE_SETS["regulation_x"] for h in found.hits)
    agency = await store_with().retrieve(
        "May a foreclosure sale follow a complete application?", "guidelines"
    )
    assert all(h.source.kind in SOURCE_SETS["guidelines"] for h in agency.hits)


async def test_the_number_of_added_passages_is_capped() -> None:
    question = OVERTIME
    for limit in (0, 1, 2):
        found = await store_with(expand_limit=limit).retrieve(question, "guidelines")
        assert sum(1 for h in found.hits if h.found_by == ("graph",)) <= limit


async def test_nothing_found_means_nothing_is_added() -> None:
    found = await store_with().retrieve("What are the requirements for jumbo loans?")
    assert found.hits == [] and found.record.links is None


async def test_a_matched_concept_adds_the_wider_concepts_passages() -> None:
    # "overtime" is narrower than variable income, so the agency passages on it come too.
    found = await store_with(top_k=1).retrieve("How does the lender treat OT pay?", "guidelines")
    assert {"fnma-sg.B3-3.1-01.variable", "fhlmc-guide.5303.1"} & set(ids(found))
    assert any(h.relation in ("concept", "overridden_by", "overrides") for h in found.hits)


# ---------- the source of the links ----------


class Broken:
    name = "neo4j"

    async def neighbours(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        raise ConnectionError("down")


class Slow:
    name = "neo4j"

    async def neighbours(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        import asyncio

        await asyncio.sleep(5)
        return []


@pytest.mark.parametrize(("source", "reason"), [(Broken(), "service_error"), (Slow(), "timeout")])
async def test_when_neo4j_does_not_answer_the_same_links_come_from_memory(source, reason) -> None:  # type: ignore[no-untyped-def]
    question = OVERTIME
    good = store_with(top_k=1)
    broken = store_with(top_k=1, graph_query_timeout_seconds=Decimal("0.2"))
    broken.links = source
    expected = await good.retrieve(question, "guidelines")
    found = await broken.retrieve(question, "guidelines")
    assert ids(found) == ids(expected)
    assert found.record.links == f"memory:{reason}"


# ---------- what the model is shown ----------


async def test_the_prompt_shows_how_an_added_passage_relates_to_a_hit() -> None:
    found = await store_with(top_k=1).retrieve(OVERTIME, "guidelines")
    text = format_passages(found.hits)
    assert "Link: this passage overrides [1]" in text
    assert text.index("[1]") < text.index("Link:")


# ---------- the concepts file ----------


def test_every_concept_names_passages_and_wider_concepts_that_exist() -> None:
    from app.rag.lint import lint_concepts

    store = get_rag_store()
    passages = {pid: store.raw(pid) for pid in store.passage_ids()}
    assert lint_concepts(load_concepts(sources_dir() / "concepts.yaml"), passages) == []  # type: ignore[arg-type]


def test_the_linter_reports_a_shared_alias_and_a_missing_target() -> None:
    from app.rag.concepts import Concept, ConceptsFile
    from app.rag.lint import lint_concepts

    file = ConceptsFile(
        version="t",
        label="illustrative",
        source="t",
        concepts=[
            Concept(id="a", phrase="alpha", aliases=["AL"], passages=["x.gone"]),
            Concept(id="b", phrase="beta", aliases=["al"], broader="missing"),
        ],
    )
    text = "\n".join(str(i) for i in lint_concepts(file, {}))
    assert "not loaded: x.gone" in text and "also belongs to a" in text
    assert "broader concept does not exist: missing" in text


def test_the_concepts_file_is_versioned_and_labelled() -> None:
    file = load_concepts(sources_dir() / "concepts.yaml")
    assert file.label == "illustrative" and file.version
    assert isinstance(ConceptIndex(file).by_id["debt_to_income"].aliases, list)


async def test_the_four_way_report_shows_what_each_step_changes() -> None:
    from app.rag.evaluate import VARIANTS, expansion_report

    report = await expansion_report()
    assert set(report["variants"]) == set(VARIANTS)
    totals = {name: v["all_questions"] for name, v in report["variants"].items()}
    assert totals["baseline"]["passages_added_by_graph"] == 0
    assert totals["alias_only"]["passages_added_by_graph"] == 0
    assert totals["graph_only"]["passages_added_by_graph"] > 0
    # the alias step finds what plain words cannot; the link step adds the overriding overlay
    alias = report["variants"]["alias_only"]["sets"]["alias"]["any_expected_found"]
    assert (
        alias == "3/3"
        and report["variants"]["baseline"]["sets"]["alias"]["any_expected_found"] == "0/3"
    )
    assert totals["graph_only"]["override_missed"] <= totals["baseline"]["override_missed"]
    assert report["variants"]["graph_only"]["sets"]["linked"]["all_expected_found"] == "2/2"


# ---------- the multi-hop demo question ----------

MULTI_HOP = "How does Freddie Mac treat a borrower who defaults on a repayment plan?"
CHAIN = [
    "fhlmc-svc.9203.2.b.failed",  # 1 hop from the plan requirements the words find
    "fhlmc-svc.9203.2.b.failed-payment-deferral",  # 2 hops
    "fhlmc-svc.9203.2.b.failed-flex-modification",  # 3 hops
]


def shipped(**changes: object) -> RagStore:
    """The store with the settings in rag.yaml (meaning search off, so no network is needed)."""
    config = get_rag_config().model_copy(update={"retrieval": "lexical", **changes})
    return build_store(config=config)


async def test_the_shipped_settings_follow_a_failed_repayment_plan_to_its_next_steps() -> None:
    found = await shipped().retrieve(MULTI_HOP, "guidelines")
    assert set(CHAIN) <= set(ids(found))
    # None of the chain is found by the words of the question: it all comes through links.
    assert not set(CHAIN) & {h.passage.id for h in found.hits if h.found_by != ("graph",)}


async def test_one_hop_stops_at_the_failed_plan_and_never_reaches_the_flex_modification() -> None:
    found = await shipped(max_hops=1, expand_limit=3).retrieve(MULTI_HOP, "guidelines")
    assert CHAIN[0] in ids(found)
    assert not set(CHAIN[1:]) & set(ids(found))
