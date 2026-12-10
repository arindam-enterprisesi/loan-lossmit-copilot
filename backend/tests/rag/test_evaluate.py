"""The evaluation: two question sets, three kinds of search, the success criteria and the sweep
(user story 5). The embedding provider is a fake.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.rag import evaluate
from app.rag.evaluate import (
    CUT_OFFS,
    PASSAGE_TEXTS,
    QUESTIONS,
    EvalQuestion,
    EvaluationError,
    RewordedSet,
    comparison_report,
    format_sweep,
    load_reworded,
    sc002,
    sc003,
    sweep_report,
)
from app.rag.sources import SOURCE_SETS
from app.rag.store import build_store
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

# Questions already measured while the feature was designed (spec.md "Context", research.md R2).
ALREADY_SEEN = (
    "Can money from a relative go toward the down payment?",
    "How do you count extra hours pay?",
    "What if one sheet of the account printout is absent?",
    "How old can a paycheck slip be?",
    "When can the lender begin to take the house after missed payments?",
    "How are cryptocurrency holdings counted?",
    "What are the funding fees on a veterans loan?",
    "How do I dispute a property tax bill?",
    "What flood insurance does a coastal home need?",
    "What is the weather in Mumbai today?",
)

SMALL = RewordedSet(
    reviewed_by=None,
    frozen_on=None,
    questions=(
        EvalQuestion("How old can a salary slip be?", "all", ("fnma-sg.B3-3.1-02",)),
        EvalQuestion("How is the interest rate reset?", "all", ()),
    ),
)


def test_the_reworded_set_covers_every_answerable_question_and_has_uncovered_ones() -> None:
    reworded = load_reworded()
    passages = set(build_store().passage_ids())
    answerable = [q for q in reworded.questions if q.expected]
    originals = [q for q in QUESTIONS if q.expected]
    assert len(answerable) >= len(originals) == 14
    assert len([q for q in reworded.questions if not q.expected]) >= 4
    for original in originals:
        assert any(set(original.expected) & set(q.expected) for q in answerable), original
    for question in reworded.questions:
        assert question.source_set in SOURCE_SETS
        assert set(question.expected) <= passages
    asked = {q.question for q in (*reworded.questions, *QUESTIONS)}
    assert len(asked) == len(reworded.questions) + len(QUESTIONS)
    assert not asked & set(ALREADY_SEEN)


@pytest.mark.parametrize(
    ("header", "reviewed"),
    [
        ("reviewed_by: null\nfrozen_on: null", False),
        ("reviewed_by: A Reviewer\nfrozen_on: null", False),
        ("reviewed_by: null\nfrozen_on: 2026-12-04", False),
        ("reviewed_by: A Reviewer\nfrozen_on: 2026-12-04", True),
    ],
)
def test_the_set_is_reviewed_only_with_a_reviewer_and_a_date(
    tmp_path: Path, header: str, reviewed: bool
) -> None:
    path = tmp_path / "set.yaml"
    path.write_text(
        f"{header}\nquestions:\n  - question: q\n    source_set: all\n    expected: []\n",
        encoding="utf-8",
    )
    assert load_reworded(path).reviewed is reviewed


def row(question: str, ok: bool, *, expected: bool = True) -> dict[str, object]:
    found = ["p"] if (ok and expected) or (not ok and not expected) else []
    return {"question": question, "expected": ["p"] if expected else [], "found": found, "ok": ok}


def test_sc002_needs_half_the_keyword_misses_rounded_up_and_loses_nothing() -> None:
    keyword = [row("a", True), row("b", False), row("c", False), row("d", False)]
    two = [row("a", True), row("b", True), row("c", True), row("d", False)]
    assert sc002(keyword, two) == {
        "keyword_misses": 3,
        "found_by_hybrid": 2,
        "needed": 2,
        "lost": [],
        "pass": True,
    }
    one = [row("a", True), row("b", True), row("c", False), row("d", False)]
    assert sc002(keyword, one)["pass"] is False
    loses = [row("a", False), row("b", True), row("c", True), row("d", True)]
    assert sc002(keyword, loses)["lost"] == ["a"] and sc002(keyword, loses)["pass"] is False


def test_sc003_fails_when_an_uncovered_question_returns_a_passage() -> None:
    assert sc003([row("a", True), row("u", True, expected=False)])["pass"] is True
    failed = sc003([row("u", False, expected=False)])
    assert failed == {"pass": False, "returned_something": ["u"]}


async def test_the_three_kinds_of_search_are_reported_side_by_side() -> None:
    report = await comparison_report(
        evaluate.MODES, gateway=meaning_gateway(FakeEmbeddings()), reworded=SMALL
    )
    modes = report["modes"]
    assert set(modes) == {"keyword", "meaning", "hybrid"}
    assert modes["keyword"]["existing"]["retrieval_hit_rate"] == "14/14"
    assert modes["meaning"]["existing"]["retrieval_hit_rate"] == "0/14"  # nothing is similar
    assert modes["hybrid"]["existing"]["retrieval_hit_rate"] == "14/14"
    assert modes["hybrid"]["existing"]["no_support_accuracy"] == "2/2"
    assert report["reworded_set"]["status"] == "unreviewed"
    assert report["criteria"]["SC-001"]["pass"] is True
    assert set(report["criteria"]) >= {"SC-001", "SC-002", "SC-003", "user_story_1_example"}
    # (the alias and link steps are off in tests; tests/rag/test_graph_expansion.py covers them)
    assert report["criteria"]["user_story_1_example"]["ok"] is False


class NoQuestions(FakeEmbeddings):
    async def aembed_query(self, text: str) -> list[float]:
        raise ConnectionError("service down")


async def test_a_search_that_falls_back_is_never_reported_as_hybrid() -> None:
    with pytest.raises(EvaluationError, match="service_error"):
        await comparison_report(("hybrid",), gateway=meaning_gateway(NoQuestions()), reworded=SMALL)


async def test_the_sweep_tries_every_text_and_cut_off_and_embeds_each_question_once() -> None:
    fake = FakeEmbeddings({"| B3-3.1-02 ": 0.305})
    report = await sweep_report(gateway=meaning_gateway(fake), reworded=SMALL)
    rows = report["rows"]
    assert len(rows) == len(PASSAGE_TEXTS) * len(CUT_OFFS)
    assert [str(c) for c in CUT_OFFS][:2] == ["0.20", "0.21"] and len(CUT_OFFS) == 21
    assert len(fake.queries) == len(set(fake.queries))
    titled = {r["min_similarity"]: r for r in rows if r["passage_text"] == "titled"}
    assert titled["0.30"]["example"] is True and titled["0.31"]["example"] is False
    assert titled["0.30"]["SC-002"] == "1 of 1 (needs 1), lost 0"
    table = format_sweep(report)
    assert "unreviewed" in table and len(table.splitlines()) == len(rows) + 2


def test_the_keyword_evaluation_still_runs_without_any_model(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert evaluate.main([]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["modes"]["keyword"]["existing"]["retrieval_hit_rate"] == "14/14"
    assert "reworded" in report["modes"]["keyword"] and "criteria" not in report


def test_answers_cannot_be_asked_of_meaning_search_alone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        evaluate.main(["--answers", "--mode", "meaning"])
