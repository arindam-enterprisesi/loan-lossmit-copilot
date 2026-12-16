"""The guideline assistant: loading, retrieval and the code checks on answers (Feature Design 5)."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.llm.gateway import Gateway
from app.llm.types import AdapterResponse
from app.rag.answer import ask, search_text, without_decision_asks, without_names
from app.rag.sources import SourceError, load_all, parse_source
from app.rag.store import build_store
from tests.llm.fakes import FakeAdapter, fake_config

STORE = build_store()


def ids(question: str, source_set: str = "all") -> list[str]:
    return [h.passage.id for h in STORE.search(question, source_set)]


# ---------- loading ----------


def test_every_source_is_loaded_and_labelled() -> None:
    sources = {s.id: s for s in STORE.source_info()}
    regulation_x = {f"reg-x-1024-{n}" for n in (35, 36, 39, 40, 41)}
    assert set(sources) == {
        "fnma-sg",
        "fhlmc-guide",
        "fhlmc-svc",
        "fnma-svc",
        "lender-overlay",
        "sample-investor-a-v1",
        *regulation_x,
    }
    # Regulation X is the eCFR text, pinned to a date; every other source is our own paraphrase.
    assert {i for i, s in sources.items() if s.label == "authoritative"} == regulation_x
    assert {s.label for i, s in sources.items() if i not in regulation_x} == {"illustrative"}
    assert all(sources[i].version and sources[i].url for i in regulation_x)
    assert sources["reg-x-1024-41"].notice and "Not legal advice" in sources["reg-x-1024-41"].notice


def test_feature_8_passage_ids_still_resolve() -> None:
    """The rules engine cites the seeded Sample Investor A IDs; Regulation X (b) keeps its ID."""
    seeded = json.loads(Path("app/db/demo/guideline_passages.json").read_text(encoding="utf-8"))
    for p in seeded["passages"]:
        assert STORE.passage(p["id"]) is not None, p["id"]
    assert "additional documents and information" in STORE.passage("reg-x-1024-41.b").text


def test_a_source_without_front_matter_or_sections_is_refused() -> None:
    with pytest.raises(SourceError, match="front-matter"):
        parse_source("## a | b\ntext")
    with pytest.raises(SourceError, match="passages"):
        parse_source("---\nid: x\ntitle: X\nkind: agency_guide\nlabel: illustrative\n---\nbody")
    with pytest.raises(SourceError, match="label"):
        parse_source("---\nid: x\ntitle: X\nkind: agency_guide\nlabel: maybe\n---\n## a | b\nt")


def test_a_missing_directory_still_loads_the_seeded_passages(tmp_path: Path) -> None:
    sources, passages = load_all(tmp_path / "nowhere")
    assert "sample-investor-a-v1" in sources
    assert "reg-x-1024-41.b" in passages


# ---------- retrieval (Feature Design 5.8 examples) ----------


def test_overtime_finds_fannie_mae_and_freddie_mac() -> None:
    found = ids("How is overtime income evaluated?")
    assert {"fnma-sg.B3-3.1-01.variable", "fhlmc-guide.5303.1"} <= set(found[:3])


def test_overlay_question_finds_the_overlay() -> None:
    assert ids("What does the lender overlay say about overtime?")[0] == "lender-overlay.LO-1"


def test_jumbo_loans_find_nothing() -> None:
    assert ids("What are the requirements for jumbo loans?") == []


def test_missing_document_in_an_application_finds_1024_41_b() -> None:
    q = "The application is missing a bank statement. What must the servicer do?"
    assert (
        "reg-x-1024-41.b" in ids(q, "regulation_x")[:2]
    )  # (c)(2)(iv), on a facially complete one, ranks first


def test_a_named_section_is_looked_up_directly() -> None:
    hits = STORE.search("What does 1024.41(b) require?")
    assert hits[0].passage.id == "reg-x-1024-41.b" and hits[0].direct
    assert ids("Show me B3-4.2-02")[0] == "fnma-sg.B3-4.2-02"


def test_source_sets_limit_the_search() -> None:
    assert all(i.startswith("reg-x") for i in ids("servicer application", "regulation_x"))
    assert not any(i.startswith("reg-x") for i in ids("servicer application", "guidelines"))


# ---------- the answer and its checks ----------


def reply(body: dict[str, Any]) -> AdapterResponse:
    return AdapterResponse(text=json.dumps(body), input_tokens=900, output_tokens=200)


def s(text: str, *markers: int, quote: str | None = None) -> dict[str, Any]:
    return {"text": text, "citations": list(markers), "quote": quote}


async def run(question: str, body: dict[str, Any], **kwargs: Any) -> Any:
    adapter = FakeAdapter([reply(body)])
    answer = await ask(
        question, gateway=Gateway({"fake": adapter}, fake_config()), store=STORE, **kwargs
    )
    return answer, adapter


OVERTIME = "How is overtime income evaluated?"


async def test_overtime_answer_with_side_by_side_sources() -> None:
    hits = STORE.search(OVERTIME)
    fnma = 1 + [h.passage.id for h in hits].index("fnma-sg.B3-3.1-01.variable")
    fhlmc = 1 + [h.passage.id for h in hits].index("fhlmc-guide.5303.1")
    answer, adapter = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [
                s("Fannie Mae expects at least two years of overtime history.", fnma),
                s(
                    "Freddie Mac accepts at least 12 months with positive factors.",
                    fhlmc,
                    quote="A history of at least 12 months may be acceptable",
                ),
            ],
            "comparison": {"topic": "Overtime history", "markers": [fnma, fhlmc]},
            "facts_to_check": ["ignored without a case"],
        },
    )
    assert answer.status == "answered"
    assert [c["passage_id"] for c in answer.citations] == [
        "fnma-sg.B3-3.1-01.variable",
        "fhlmc-guide.5303.1",
    ]
    assert [x["citations"] for x in answer.sentences] == [[1], [2]]
    assert answer.comparison == {"topic": "Overtime history", "markers": [1, 2]}
    assert answer.facts_to_check == []
    assert answer.removed_sentences == 0
    assert answer.notice is None
    user = adapter.requests[0].messages[0].content
    assert "| section 5303.1: Overtime and bonus income | illustrative" in user
    assert "(no case attached)" in user
    assert "data" in (adapter.requests[0].system or "")


async def test_failing_sentences_are_removed_and_counted() -> None:
    answer, _ = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [
                s("No citation here."),
                s("Cites a passage that was not retrieved.", 42),
                s("Made-up quote.", 1, quote="overtime is always fine"),
                s("Overtime needs 36 months of history.", 1),  # 36 is in no cited passage
                s("The borrower is eligible.", 1),
                s("Overtime may be used with a history of receipt.", 1),
            ],
            "comparison": None,
            "facts_to_check": [],
        },
    )
    assert answer.removed_sentences == 5
    assert [r["reason"] for r in answer.removed] == [
        "no citation",
        "cites a passage that was not retrieved",
        "quotation is not in the cited passage",
        "a figure is not in the cited passages: 36",
        "decision wording",
    ]
    assert len(answer.sentences) == 1 and answer.status == "answered"


def test_without_names_removes_name_words_and_near_misses_only() -> None:
    names = ["Angela Whitfield", "Mo"]
    assert (
        without_names("Is Angela Whitefield eligible for a repayment plan?", names)
        == "Is eligible for a repayment plan?"
    )
    assert without_names("What does the guide say about overtime?", names) == (
        "What does the guide say about overtime?"
    )  # nothing like a name: unchanged
    assert without_names("How is overtime income evaluated?", []) == (
        "How is overtime income evaluated?"
    )
    assert "whitfield" not in without_names("Whitfield's file", ["Whitfield"]).lower()


async def test_case_names_are_left_out_of_the_search_but_not_out_of_the_prompt() -> None:
    typed = "How is overtime income evaluated for Zorblat Quenby?"
    hidden, _ = await run(typed, {"status": "answered", "sentences": [], "comparison": None})
    assert hidden.status == "no_support"  # two words no guide uses hide every passage

    answer, adapter = await run(
        typed,
        {
            "status": "answered",
            "sentences": [s("Overtime may be used with a history of receipt.", 1)],
            "comparison": None,
            "facts_to_check": [],
        },
        case_names=["Zorblat Quenby"],
    )
    assert answer.status == "answered"
    assert typed in adapter.requests[0].messages[0].content


def test_decision_asking_words_are_left_out_of_the_search() -> None:
    assert without_decision_asks("Is the borrower eligible for a repayment plan?") == (
        "Is the borrower for a repayment plan?"
    )
    assert without_decision_asks("Who qualifies? Eligibility rules for forbearance") == (
        "Who ? rules for forbearance"
    )
    # A real Regulation X term is kept, and so is a question with none of these words.
    assert without_decision_asks("What is a qualified written request?") == (
        "What is a qualified written request?"
    )
    assert search_text(
        "is angela whitefield eligible for repayment plan?", ["Angela Whitfield"]
    ) == ("is for repayment plan?")


async def test_asking_who_is_eligible_still_finds_the_repayment_plan_passages() -> None:
    typed = "is angela whitefield eligible for repayment plan?"
    answer, adapter = await run(
        typed,
        {
            "status": "answered",
            "sentences": [
                s("A servicer considers a repayment plan when the hardship has passed.", 1)
            ],
            "comparison": None,
            "facts_to_check": [],
        },
        case_names=["Angela Whitfield"],
    )
    assert answer.status == "answered"
    assert any(
        "repayment-plan" in r["passage_id"]
        or "9203.2" in r["passage_id"]
        or "D2-3.2-02" in r["passage_id"]
        for r in answer.retrieved
    )
    assert typed in adapter.requests[0].messages[0].content  # the model gets it as typed


async def test_the_prompt_answers_a_question_about_a_borrower_instead_of_refusing_it() -> None:
    """answer@3: "is X eligible" gets what the passages require plus facts to check, no verdict."""
    _, adapter = await run(
        "is the borrower eligible for a repayment plan?",
        {"status": "no_support", "sentences": [], "comparison": None, "facts_to_check": []},
        case_facts=["Case LM-0001 (loss_mitigation)"],
    )
    system = adapter.requests[0].system or ""
    assert "whether a borrower or a case meets a condition" in system
    assert "you do not refuse it either" in system
    assert "Never state or suggest that a borrower meets or fails a requirement" in system
    assert "Never use the words approve, deny, offer, eligible or qualifies" in system


async def test_a_quotation_that_is_too_long_is_dropped_and_the_sentence_stays() -> None:
    limit = STORE.config.max_quote_chars
    passage = STORE.search(OVERTIME)[0].passage.text
    assert len(passage) > limit + 5  # a passage long enough to quote too much of
    answer, _ = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [
                s("Overtime may be used with a history of receipt.", 1, quote=passage[: limit + 5]),
            ],
            "comparison": None,
            "facts_to_check": [],
        },
    )
    assert answer.status == "answered" and answer.removed_sentences == 0
    assert [x["text"] for x in answer.sentences] == [
        "Overtime may be used with a history of receipt."
    ]
    assert "quote" not in answer.sentences[0]


async def test_a_too_long_quotation_does_not_excuse_a_figure_that_is_not_in_the_passage() -> None:
    limit = STORE.config.max_quote_chars
    passage = STORE.search(OVERTIME)[0].passage.text
    answer, _ = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [s("Overtime needs 36 months of history.", 1, quote=passage[: limit + 5])],
            "comparison": None,
            "facts_to_check": [],
        },
    )
    assert answer.status == "no_support"
    assert [r["reason"] for r in answer.removed] == ["a figure is not in the cited passages: 36"]


# Regulation X (b) is the first hit: its five-day acknowledgement is the figure these tests cite.
DAYS_QUESTION = "How many days does a servicer have to evaluate a complete application?"


@pytest.mark.parametrize(
    "text",
    [
        "Under 12 CFR 1024.41, the servicer notifies the borrower within 5 days.",
        "Under 12 C.F.R. § 1024.41(b), the servicer notifies the borrower within 5 days.",
        "Section 1024.41 has the servicer notify the borrower within 5 days.",
        "Under § 1024.41, the servicer notifies the borrower within 5 days.",
        "Under 1024.41(b), the servicer notifies the borrower within 5 days.",
    ],
)
async def test_naming_the_cited_regulation_is_not_an_unsupported_figure(text: str) -> None:
    answer, _ = await run(
        DAYS_QUESTION,
        {"status": "answered", "sentences": [s(text, 1)], "comparison": None, "facts_to_check": []},
        source_set="regulation_x",
    )
    assert answer.removed == []
    assert answer.sentences[0]["text"] == text


@pytest.mark.parametrize(
    ("text", "unverified"),
    [
        ("Under 12 CFR 1024.41, the servicer has 12 days.", "12"),  # the title frees no number
        ("Under 12 CFR 1024.41, the servicer has 41 days.", "41"),
        ("Under 12 CFR 1024.40, the servicer notifies the borrower.", "12, 1024.40"),
        ("Under 12 CFR 1024.419, the servicer notifies the borrower.", "12, 1024.419"),
        ("The fee is 1024.41 dollars.", "1024.41"),
    ],
)
async def test_other_figures_beside_a_regulation_name_are_still_checked(
    text: str, unverified: str
) -> None:
    answer, _ = await run(
        DAYS_QUESTION,
        {"status": "answered", "sentences": [s(text, 1)], "comparison": None, "facts_to_check": []},
        source_set="regulation_x",
    )
    assert [r["reason"] for r in answer.removed] == [
        f"a figure is not in the cited passages: {unverified}"
    ]


async def test_a_regulation_name_needs_a_citation_of_that_regulation() -> None:
    answer, _ = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [s("Under 12 CFR 1024.41, overtime may be used.", 1)],
            "comparison": None,
            "facts_to_check": [],
        },
        source_set="guidelines",
    )
    # the cited Freddie Mac passage contains "12" (months), not the regulation's number
    assert [r["reason"] for r in answer.removed] == [
        "a figure is not in the cited passages: 1024.41"
    ]


async def test_everything_removed_means_no_support() -> None:
    answer, _ = await run(
        OVERTIME,
        {
            "status": "answered",
            "sentences": [s("Uncited.")],
            "comparison": None,
            "facts_to_check": [],
        },
    )
    assert answer.status == "no_support" and answer.removed_sentences == 1


async def test_no_passage_means_no_model_call() -> None:
    adapter = FakeAdapter([])
    answer = await ask(
        "What are the requirements for jumbo loans?",
        gateway=Gateway({"fake": adapter}, fake_config()),
        store=STORE,
    )
    assert answer.status == "no_support"
    assert adapter.requests == []


async def test_regulation_answer_carries_the_notice_and_facts_to_check() -> None:
    q = DAYS_QUESTION
    answer, adapter = await run(
        q,
        {
            "status": "answered",
            "sentences": [
                s(
                    "Within 5 days after receipt the servicer notifies the borrower whether the "
                    "application is complete or incomplete.",
                    1,
                ),
            ],
            "comparison": None,
            "facts_to_check": [
                "The date the application was received",
                "Whether the borrower qualifies",  # decision wording: dropped
            ],
        },
        source_set="regulation_x",
        case_facts=["Missing: the August 2026 bank statement"],
    )
    assert answer.citations[0]["passage_id"] == "reg-x-1024-41.b"
    assert answer.notice == "Not legal advice; confirm with your compliance team."
    assert answer.facts_to_check == ["The date the application was received"]
    assert "- Missing: the August 2026 bank statement" in adapter.requests[0].messages[0].content


def test_the_evaluation_set_retrieves_every_expected_passage() -> None:
    """Feature Design 5.8: retrieval hit rate on the fixed question set (no model call)."""
    from app.rag.evaluate import QUESTIONS, retrieval_report

    report = retrieval_report(STORE)
    assert len(QUESTIONS) >= 15
    answerable = sum(1 for q in QUESTIONS if q.expected)
    assert report["retrieval_hit_rate"] == f"{answerable}/{answerable}"
    unanswerable = len(QUESTIONS) - answerable
    assert report["no_support_accuracy"] == f"{unanswerable}/{unanswerable}"
