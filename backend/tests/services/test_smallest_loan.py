"""When no loan fits: the smallest loan the policy allows, on the longest term it allows, and the
checks that move with the amount and the term that are still not within policy on it.

The numbers are worked out by the loan calculator; nothing here calls a model.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.services.credit_policy import get_pack
from app.services.personal_loan import TERMS_RULES, Inputs, evaluate, money, smallest_loan

PACK = get_pack()
DAY = date(2026, 12, 18)

# Trevor's file: the money left each month is below the minimum even before the loan.
TIGHT = Inputs(
    reference_date=DAY,
    amount=Decimal("8000"),
    term_months=36,
    purpose="vehicle",
    date_of_birth=date(1990, 1, 1),
    resident=True,
    employment_type="permanent",
    months_employed=48,
    household_size=1,
    gross_income=Decimal("3000"),
    net_income=Decimal("2500"),
    housing_cost=Decimal("600"),
    living_costs=Decimal("1927.56"),
    debt_payments=Decimal("520"),
    unsecured_balance=Decimal("6000"),
    credit_score=720,
)
ROOMY = replace(
    TIGHT, gross_income=Decimal("6000"), net_income=Decimal("4800"), debt_payments=Decimal("300")
)


def not_within(inputs: Inputs) -> set[str]:
    return {
        r.rule_id
        for r in smallest_loan(PACK, inputs).still_not_within  # type: ignore[union-attr]
    }


def test_the_smallest_loan_is_the_least_amount_on_the_longest_term_the_policy_allows() -> None:
    smallest = smallest_loan(PACK, TIGHT)

    assert smallest is not None
    assert smallest.inputs.amount == PACK.value("amount_min", DAY) == Decimal("1000")
    assert smallest.inputs.term_months == int(PACK.value("term_max_months", DAY) or 0) == 84
    assert smallest.evaluation == evaluate(PACK, smallest.inputs)


def test_a_check_that_fails_even_on_the_smallest_loan_is_named() -> None:
    smallest = smallest_loan(PACK, TIGHT)

    assert smallest is not None
    [rule] = smallest.still_not_within
    assert (rule.rule_id, rule.status) == ("R-RESIDUAL", "outside")
    # Income less debts, the smallest loan's instalment, housing and living costs, by hand.
    instalment = smallest.evaluation.instalment
    assert instalment is not None
    left = Decimal("2500") - Decimal("520") - instalment - Decimal("600") - Decimal("1927.56")
    assert left < 0
    assert rule.detail == f"BBD {money(left)} left against a minimum of 300.00."


@pytest.mark.parametrize("amount", ["1000", "3000", "8000", "15000"])
@pytest.mark.parametrize("months", [12, 36, 60, 84])
def test_no_amount_or_term_does_better_than_the_smallest_loan(amount: str, months: int) -> None:
    """The claim "no choice of amount or term changes that" holds on a grid of choices."""
    tried = evaluate(PACK, replace(TIGHT, amount=Decimal(amount), term_months=months))

    outside = {
        r.rule_id for r in tried.results if r.rule_id in TERMS_RULES and r.status != "within"
    }
    assert not_within(TIGHT) <= outside


def test_nothing_is_named_when_a_smaller_loan_would_pass_every_such_check() -> None:
    assert not_within(ROOMY) == set()


def test_a_figure_the_policy_does_not_give_means_no_answer() -> None:
    assert smallest_loan(replace(PACK, parameters=[]), TIGHT) is None
