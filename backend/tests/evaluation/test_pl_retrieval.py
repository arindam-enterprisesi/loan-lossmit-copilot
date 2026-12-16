"""The retrieval comparison for the Personal Banking library: its questions and its scoring."""

from __future__ import annotations

from app.agents.personal_banking.case import policy_store
from app.evaluation.pl_retrieval import QUESTIONS, Outcome, Question, summarise


def test_every_expected_passage_is_in_the_library() -> None:
    store = policy_store()
    for q in QUESTIONS:
        for pid in q.expected:
            assert store.raw(pid) is not None, (q.text, pid)


def test_the_question_set_has_questions_with_no_support_and_multi_step_ones() -> None:
    assert any(not q.expected for q in QUESTIONS)
    assert any(q.need_all and len(q.expected) > 1 for q in QUESTIONS)
    assert len({q.text for q in QUESTIONS}) == len(QUESTIONS)


def test_a_question_needs_any_expected_passage_or_all_of_them() -> None:
    one = Question("q", ("a", "b"))
    assert Outcome(one, ("b", "x")).found
    assert not Outcome(one, ("x",)).found
    every = Question("q", ("a", "b"), need_all=True)
    assert not Outcome(every, ("a",)).found
    assert Outcome(every, ("b", "a", "x")).found


def test_a_question_with_no_support_should_return_nothing() -> None:
    silent = Question("q", ())
    assert Outcome(silent, ()).found
    assert not Outcome(silent, ("a",)).found
    assert Outcome(silent, ("a", "b")).noise == 2
    assert Outcome(Question("q", ("a",)), ("x", "y")).noise == 0


def test_the_summary_counts_answers_quiet_and_noise() -> None:
    outcomes = [
        Outcome(Question("a", ("p",)), ("p", "q")),
        Outcome(Question("b", ("p",)), ()),
        Outcome(Question("c", ()), ("z",)),
        Outcome(Question("d", ()), ()),
    ]
    assert summarise(outcomes) == {
        "answered": 1,
        "answerable": 2,
        "quiet": 1,
        "no_support": 2,
        "noise": 1,
        "returned": 0.8,
    }
