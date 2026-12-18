"""A consolidation loan names the balance it pays off and any rise in total debt, and a condition
asking for a recorded check is met only once that check is on the file. Nothing calls a model.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.personal_banking.case import (
    DEBT_CHANGE,
    build_findings,
    with_consolidation_conditions,
    with_debt_change,
)
from app.db.enums import CheckKind, FileNoteKind
from app.services.credit_policy import get_pack
from app.services.personal_loan import Inputs, evaluate
from app.services.pl_underwriting import checks_named, met_key, met_note, topics_of
from tests.services.test_smallest_loan import TIGHT

PACK = get_pack()

# Shanelle's debts: a 9,500 loan at 900 a month (paid off) and a 4,200 card at 210 (stays).
CONSOLIDATING = replace(
    TIGHT,
    amount=Decimal("15000"),
    term_months=48,
    purpose="debt_consolidation",
    debt_payments=Decimal("1110"),
    unsecured_balance=Decimal("13700"),
    settled_balance=Decimal("9500"),
    settled_payments=Decimal("900"),
    settled_unsecured=Decimal("9500"),
)


def findings_for(inputs: Inputs) -> list[Any]:
    assessment = SimpleNamespace(
        row=SimpleNamespace(id="evaluation"),
        evaluation=evaluate(PACK, inputs),
        facts=SimpleNamespace(inputs=inputs, comparisons=[]),
    )
    return build_findings(assessment)  # type: ignore[arg-type]


def debt_sentences(inputs: Inputs) -> str:
    return next(f.draft.detail for f in findings_for(inputs) if f.code == DEBT_CHANGE)


def test_the_balance_paid_off_and_the_rise_in_total_debt_are_figures() -> None:
    result = evaluate(PACK, CONSOLIDATING)

    assert result.figure("balance_paid_off") == Decimal("9500")
    assert result.figure("total_debt_rise") == Decimal("5500")


def test_the_sentences_give_the_balance_not_the_monthly_payment() -> None:
    assert debt_sentences(CONSOLIDATING) == (
        "This loan of BBD 15,000.00 pays off BBD 9,500.00 of existing balances; their payments "
        "of BBD 900.00 a month stop. Total debt goes up by BBD 5,500.00. Unsecured borrowing "
        "goes from BBD 13,700.00 to BBD 19,200.00."
    )


def test_a_loan_no_larger_than_what_it_pays_off_does_not_raise_total_debt() -> None:
    sentences = debt_sentences(replace(CONSOLIDATING, amount=Decimal("9500")))

    assert "Total debt does not go up." in sentences


@pytest.mark.parametrize("amount", ["15000", "5000"])
def test_debts_that_are_not_counted_as_paid_off_leave_the_whole_loan_as_a_rise(
    amount: str,
) -> None:
    nothing = replace(
        CONSOLIDATING,
        amount=Decimal(amount),
        settled_balance=Decimal(0) if amount == "15000" else Decimal("9500"),
        settled_payments=Decimal(0) if amount == "15000" else Decimal("900"),
        settled_unsecured=Decimal(0) if amount == "15000" else Decimal("9500"),
    )

    result = evaluate(PACK, nothing)

    assert result.figure("balance_paid_off") == Decimal(0)
    assert result.figure("total_debt_rise") == Decimal(amount)
    assert "No existing debt is counted as paid off" in debt_sentences(nothing)


def test_any_other_loan_has_no_consolidation_figure_or_finding() -> None:
    assert evaluate(PACK, TIGHT).figure("total_debt_rise") is None
    assert DEBT_CHANGE not in {f.code for f in findings_for(TIGHT)}


def test_code_puts_its_own_sentences_first_under_what_to_review() -> None:
    narrative = {"summary": "S.", "points_to_review": ["Check the plan."]}

    changed = with_debt_change(narrative, findings_for(CONSOLIDATING))

    assert changed["points_to_review"] == [debt_sentences(CONSOLIDATING), "Check the plan."]
    assert with_debt_change(narrative, findings_for(TIGHT)) == narrative


@pytest.mark.parametrize(
    ("words", "kinds"),
    [
        ("Record the sanctions and AML check.", {CheckKind.SANCTIONS_AML}),
        ("Record the existing exposure check.", {CheckKind.EXISTING_EXPOSURE}),
        (
            "Record the existing exposure check confirming that aggregate exposure has been "
            "assessed.",
            {CheckKind.EXISTING_EXPOSURE},
        ),
        ("Record the employer check.", {CheckKind.EMPLOYER}),
        ("Provide a letter from your employer.", set()),
        ("Record whether settlement proceeds are paid directly to the creditors.", set()),
    ],
)
def test_which_checks_a_condition_asks_for(words: str, kinds: set[CheckKind]) -> None:
    assert checks_named(words) == kinds


def test_a_note_does_not_meet_a_condition_until_its_check_is_recorded() -> None:
    condition: Any = SimpleNamespace(text="Record the sanctions and AML check.", edited_text=None)
    note: Any = object()
    notes = {(FileNoteKind.CONDITION_MET.value, met_key(condition)): note}

    assert met_note(condition, notes, frozenset({CheckKind.EMPLOYER})) is None
    assert met_note(condition, notes, frozenset({CheckKind.SANCTIONS_AML})) is note


def test_what_is_left_after_a_payoff_is_not_called_what_was_already_owed() -> None:
    def working(inputs: Inputs) -> str:
        figures = evaluate(PACK, inputs).figures
        return next(f.working for f in figures if f.name == "unsecured_exposure")

    assert working(CONSOLIDATING).startswith(
        "4,200.00 still owed after 9,500.00 is paid off + 15,000.00 this loan"
    )
    unpaid = replace(
        CONSOLIDATING,
        settled_balance=Decimal(0),
        settled_payments=Decimal(0),
        settled_unsecured=Decimal(0),
    )
    assert working(unpaid).startswith("13,700.00 already owed + ")


def test_the_writers_sentences_on_how_total_debt_changes_are_taken_out() -> None:
    # Sentences a real Writer wrote for this file, two of them wrong.
    narrative = {
        "summary": (
            "Debt consolidation requires enhanced review. The total debt including this loan is "
            "BBD 19,200.00, which is BBD 5,500.00 more than the balances paid off. The debt "
            "service ratio is 13.85%."
        ),
        "strengths": ["Residual income of BBD 1,375.98 exceeds the minimum of BBD 300.00."],
        "points_to_review": [
            "Debt consolidation requires enhanced review under policy. The total unsecured debt "
            "including this loan rises by BBD 5,500.00, from BBD 4,200.00 existing to BBD "
            "19,200.00 total.",
            "Monthly debt payments fall from BBD 1,110.00 to BBD 210.00.",
            "Unsecured borrowing goes from BBD 4,200.00 to BBD 19,200.00.",
            "The file should show the rationale for the net increase in total debt.",
        ],
    }

    changed = with_debt_change(narrative, findings_for(CONSOLIDATING))

    assert changed["summary"] == (
        "Debt consolidation requires enhanced review. The debt service ratio is 13.85%."
    )
    assert changed["strengths"] == narrative["strengths"]
    assert changed["points_to_review"] == [
        debt_sentences(CONSOLIDATING),
        "Debt consolidation requires enhanced review under policy.",
        "Monthly debt payments fall from BBD 1,110.00 to BBD 210.00.",
        "The file should show the rationale for the net increase in total debt.",
    ]


@pytest.mark.parametrize(
    ("words", "topics"),
    [
        # The wordings a real Writer used for the same three requests, run after run.
        ("Verify that loan proceeds will be settled directly to the creditors.", {"settlement"}),
        (
            "Record whether settlement of the debts will be made directly to creditors.",
            {"settlement"},
        ),
        ("Record whether revolving limits on the debts will be closed or reduced.", {"revolving"}),
        ("Document the clear rationale for the total debt increase of BBD 5,500.00.", {"increase"}),
        ("Explain why the increase in total unsecured debt is necessary.", {"increase"}),
        ("Provide your latest payslip.", set()),
    ],
)
def test_what_a_consolidation_condition_is_about(words: str, topics: set[str]) -> None:
    assert topics_of(words) == topics


@pytest.mark.parametrize(("kind", "revolving"), [("loan", False), ("credit_card", True)])
def test_code_writes_the_consolidation_conditions(kind: str, revolving: bool) -> None:
    assessment: Any = SimpleNamespace(
        evaluation=evaluate(PACK, CONSOLIDATING),
        facts=SimpleNamespace(debts=[{"kind": kind, "paid_off": True}]),
    )
    findings = findings_for(CONSOLIDATING)
    own = next(f.id for f in findings if f.code == DEBT_CHANGE)
    drafted = [
        {"text": "Settle directly with the creditors.", "priority": "attention"},
        {
            "text": "Give a reason for this loan amount.",
            "priority": "attention",
            "finding_ids": [own],
        },
        {"text": "Provide your latest payslip.", "priority": "attention", "finding_ids": []},
    ]

    texts = [t for t, _ in with_consolidation_conditions(drafted, assessment, findings)]

    assert texts[0].startswith("Confirm that the debts this loan pays off are paid directly")
    assert any("revolving" in t for t in texts) is revolving
    assert "Explain the increase in total debt of BBD 5,500.00 and how it is affordable." in texts
    assert texts[-1] == "Provide your latest payslip."
    assert len(texts) == (4 if revolving else 3)
