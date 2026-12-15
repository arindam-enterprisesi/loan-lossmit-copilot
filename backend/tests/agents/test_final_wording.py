"""The last check on a loss mitigation report before it is saved: whatever field holds it, a
sentence with decision wording, or one suggesting a recorded value be changed, is taken out.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.common.guardrails import blocked_words, iter_texts
from app.agents.loss_mitigation.final_wording import (
    CHANGE_SUGGESTION,
    DECISION_WORDING,
    EXPENSES_DOCUMENTED,
    UNRECORDED_OVERRIDE,
    CaseWording,
    suggests_change,
    tidy_lines,
    why_withheld,
    withhold,
)
from app.api.schemas.reports import agent_run_from_row
from app.db.enums import AgentRunName, AgentRunStatus
from app.db.models import AgentRun
from app.services.lm_pipeline_config import get_pipeline_config

CONFIG = get_pipeline_config().config
PATTERNS = CONFIG.change_suggestions
EXTRA = ["approval", "guarantee"]


def wording(*, nothing_overridden: bool = False) -> CaseWording:
    return CaseWording(
        change_suggestions=tuple(PATTERNS),
        documented_expenses=tuple(CONFIG.documented_expense_patterns),
        nothing_overridden=nothing_overridden,
    )


reason = why_withheld(EXTRA, wording())


@pytest.mark.parametrize(
    "sentence",
    [
        "Whether the borrower's hardship duration, now recorded as unknown, should be overridden "
        "to resolved based on documentation in the file.",
        "Whether the hardship profile duration should be overridden from unknown to resolved",
        "What reason would support such an override",
        "Whether the borrower's hardship can be confirmed as temporary given the information.",
        "The duration could be changed to resolved.",
        "A person may wish to override the surplus condition.",
        "What value should the hardship duration be to meet the 'hardship resolved' condition?",
        "What is the recorded duration, and what reason would support confirming it as resolved?",
    ],
)
def test_a_suggestion_to_change_a_recorded_value_is_found(sentence: str) -> None:
    assert suggests_change(sentence, PATTERNS)


@pytest.mark.parametrize(
    "sentence",
    [
        "Confirm the hardship duration.",
        "A person must confirm whether it is temporary, long-term, or resolved.",
        "A repayment plan is considered only when the hardship has been confirmed as resolved.",
        "A person overrode the surplus condition and recorded a reason.",
        "The surplus condition was overridden by a person.",
        "What does the file show about how long the hardship is expected to last?",
        "What does the file show that supports the recorded duration?",
        "The surplus must be zero or more to meet the condition.",
    ],
)
def test_asking_or_reporting_is_not_a_suggestion(sentence: str) -> None:
    assert not suggests_change(sentence, PATTERNS)


def test_only_the_failing_sentence_leaves_a_paragraph_and_the_record_keeps_no_text() -> None:
    value = {"lender_view": "The arrears are 5,160.00. This affects eligibility."}

    cleaned, removed = withhold(value, reason)

    assert cleaned == {"lender_view": "The arrears are 5,160.00."}
    assert removed == [{"where": "lender_view", "reason": DECISION_WORDING, "text": ""}]


def test_every_field_at_any_depth_is_checked() -> None:
    value = {
        "facts_to_check": ["The date received.", "Whether this affects eligibility"],
        "research": {"plan": {"tasks": [{"ask": "Is the borrower eligible?", "agent": "x"}]}},
        "items": ["Whether the duration should be overridden to resolved"],
    }

    cleaned, removed = withhold(value, reason)

    assert cleaned["facts_to_check"] == ["The date received."]  # a list entry is dropped
    assert cleaned["research"]["plan"]["tasks"] == [{"ask": "not available", "agent": "x"}]
    assert cleaned["items"] == []
    assert [(r["where"], r["reason"]) for r in removed] == [
        ("facts_to_check[1]", DECISION_WORDING),
        ("research.plan.tasks[0].ask", DECISION_WORDING),
        ("items[0]", CHANGE_SUGGESTION),
    ]
    assert [t for _, t in iter_texts(cleaned) if blocked_words(t, EXTRA)] == []


def test_text_that_passes_is_left_exactly_as_it_was() -> None:
    value = {"note": "First line.\nSecond line.", "count": 3, "nothing": None, "ok": True}

    assert withhold(value, reason) == (value, [])


@pytest.mark.parametrize(
    "sentence",
    [
        "The option requires both the hardship override and a non-negative surplus.",
        "What is the recorded duration, and does the file show a reason to override it?",
        "A person overrode the surplus condition.",
    ],
)
def test_with_nothing_overridden_no_sentence_may_speak_of_an_override(sentence: str) -> None:
    found = [kind for kind, _ in wording(nothing_overridden=True).problems(sentence)]

    assert UNRECORDED_OVERRIDE in found


def test_a_recorded_override_may_be_reported() -> None:
    assert wording().problems("A person overrode the surplus condition.") == []


@pytest.mark.parametrize(
    "sentence",
    [
        "She states a surplus of -70.00 after her documented expenses of 3,420.00.",
        "Documented total monthly expenses are 3,420.00.",
    ],
)
def test_expenses_are_never_called_documented(sentence: str) -> None:
    assert [kind for kind, _ in wording().problems(sentence)] == [EXPENSES_DOCUMENTED]


def test_documented_income_and_the_guides_documented_surplus_are_left_alone() -> None:
    for sentence in (
        "The documented net monthly income is 3,350.00 and stated expenses are 3,420.00.",
        "The borrower's documented monthly surplus must be zero or more.",
    ):
        assert wording(nothing_overridden=True).problems(sentence) == []


def test_the_checks_own_record_never_fails_the_checks() -> None:
    sentences = [
        "The option requires the hardship override.",
        "Her documented expenses are 3,420.00.",
        "The duration should be changed to resolved.",
    ]
    check = wording(nothing_overridden=True)
    record = [
        {"kind": kind, "problem": problem} for s in sentences for kind, problem in check.problems(s)
    ]

    assert withhold(record, why_withheld(EXTRA, check)) == (record, [])


def test_repeats_are_dropped_and_each_line_starts_with_a_capital() -> None:
    lines = [
        "whether the application was complete",
        "Whether the application was complete.",
        "The date it was received",
        "  ",
        "12 CFR 1024.41(b) applies",
    ]

    assert tidy_lines(lines) == [
        "Whether the application was complete",
        "The date it was received",
        "12 CFR 1024.41(b) applies",
    ]


def test_a_raw_agent_output_is_sent_without_decision_wording_and_stored_as_it_was() -> None:
    raw = {
        "items_for_human_review": ["Whether it qualifies as temporary.", "Confirm the duration."],
        "code_checks": [{"where": "items_for_human_review[0]", "problem": "uses qualifies"}],
    }
    row = AgentRun(
        id=uuid.uuid4(),
        agent=AgentRunName.WRITER,
        attempt=1,
        status=AgentRunStatus.SUCCEEDED,
        output=raw,
    )

    sent = agent_run_from_row(row).output

    assert sent == {
        "items_for_human_review": ["Confirm the duration."],
        "code_checks": [{"where": "items_for_human_review[0]", "problem": "not available"}],
    }
    assert row.output == raw and len(raw["items_for_human_review"]) == 2  # the audit record
