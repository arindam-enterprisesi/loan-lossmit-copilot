"""Worked examples from the credit policy v0.9 and the Barbados addendum (illustrative)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.db.enums import CheckKind, CheckResult, Lane
from app.services.credit_policy import get_pack
from app.services.personal_loan import (
    REQUIRED_CHECKS,
    Inputs,
    debt_service_ratio,
    evaluate,
    monthly_instalment,
)

D = Decimal
# docs/credit-policy/bb-addendum-draft.md, B.1
EXAMPLE = Inputs(
    reference_date=date(2026, 12, 7),
    amount=D("20000"),
    term_months=60,
    purpose="home_improvement",
    date_of_birth=date(1990, 5, 1),
    resident=True,
    employment_type="permanent",
    months_employed=48,
    household_size=2,
    gross_income=D("5000"),
    net_income=D("3900"),
    housing_cost=D("1000"),
    debt_payments=D("400"),
    unsecured_balance=D("3000"),
    credit_score=690,
)


def _status(inputs: Inputs, rule_id: str) -> str:
    return next(r.status for r in evaluate(get_pack(), inputs).results if r.rule_id == rule_id)


def test_policy_debt_service_example() -> None:
    assert debt_service_ratio(D("1000"), D("1900"), D("8000")) == D("0.362500")


def test_barbados_worked_example() -> None:
    result = evaluate(get_pack(), EXAMPLE)
    assert result.grade == "standard"
    assert result.annual_rate == D("8.75")
    assert result.instalment == D("412.74")
    assert result.figure("debt_service_ratio") == D("0.162548")
    assert result.figure("residual_income") == D("802.22")
    assert result.figure("unsecured_exposure") == D("23000")
    assert result.lane == Lane.NO_EXCEPTIONS_FOUND
    # Above BBD 20,000 of unsecured exposure: a second person reviews it.
    assert result.second_review_reasons == ("above_credit_officer_authority",)
    # Proof of other income is only asked for when other income is claimed.
    assert set(result.pending_checks) == {k.value for k in REQUIRED_CHECKS}


def test_instalment_without_interest() -> None:
    assert monthly_instalment(D("1200"), D("0"), 12) == D("100.00")


@pytest.mark.parametrize(
    ("debts", "status"),
    [("1300", "within"), ("1500", "review"), ("1700", "exception"), ("1900", "prohibited")],
)
def test_debt_service_bands(debts: str, status: str) -> None:
    assert _status(replace(EXAMPLE, debt_payments=D(debts)), "R-DSR") == status


def test_money_left_below_the_minimum_is_outside_policy() -> None:
    result = evaluate(get_pack(), replace(EXAMPLE, debt_payments=D("1000")))
    assert result.lane == Lane.OUTSIDE_POLICY
    assert _status(replace(EXAMPLE, debt_payments=D("1000")), "R-RESIDUAL") == "outside"


def test_a_missing_figure_cannot_be_checked_and_wins_the_lane() -> None:
    result = evaluate(get_pack(), replace(EXAMPLE, net_income=None, credit_score=500))
    assert result.lane == Lane.INFORMATION_MISSING


def test_an_unconfirmed_value_is_not_used() -> None:
    pack = get_pack()
    parameters = tuple(
        p.model_copy(update={"status": "unconfirmed"}) if p.key == "residual_income_min" else p
        for p in pack.parameters
    )
    changed = replace(pack, parameters=parameters)
    result = evaluate(changed, EXAMPLE)
    assert next(r for r in result.results if r.rule_id == "R-RESIDUAL").status == "cannot_check"
    assert changed.parameter("residual_income_min", date(2026, 12, 7)) is None


def test_revised_terms_stay_open_for_fourteen_days() -> None:
    assert get_pack().value("revised_terms_days", date(2026, 12, 7)) == D("14")  # BB-22


def test_a_recorded_sanctions_issue_is_prohibited() -> None:
    checks = ((CheckKind.SANCTIONS_AML.value, CheckResult.ISSUE_FOUND.value),)
    assert _status(replace(EXAMPLE, checks=checks), "R-SANCTIONS") == "prohibited"


def test_no_score_is_a_thin_file_review() -> None:
    result = evaluate(get_pack(), replace(EXAMPLE, credit_score=None))
    assert result.grade == "elevated"
    assert result.lane == Lane.EXCEPTIONS_TO_REVIEW


def test_pensionable_age_rises_with_the_date() -> None:
    pack = get_pack()
    assert pack.value("pensionable_age", date(2027, 6, 1)) == D("67")
    assert pack.value("pensionable_age", date(2030, 6, 1)) == D("67.5")
    assert pack.value("pensionable_age", date(2035, 6, 1)) == D("68")
