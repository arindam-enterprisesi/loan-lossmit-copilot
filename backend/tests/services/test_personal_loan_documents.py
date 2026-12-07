"""Old or expired documents, debts a loan pays off, and a bank check that found a problem."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.services.credit_policy import get_pack
from app.services.personal_loan import CANNOT_CHECK, WITHIN, Evaluation, Inputs, evaluate

ON = date(2026, 12, 7)


def _evaluate(**changes: Any) -> Evaluation:
    base: dict[str, Any] = {
        "reference_date": ON,
        "amount": Decimal("15000"),
        "term_months": 48,
        "purpose": "debt_consolidation",
        "date_of_birth": date(1985, 2, 14),
        "resident": True,
        "employment_type": "permanent",
        "months_employed": 100,
        "household_size": 1,
        "gross_income": Decimal("4200"),
        "net_income": Decimal("3300"),
        "housing_cost": Decimal("700"),
        "debt_payments": Decimal("1110"),
        "unsecured_balance": Decimal("13700"),
        "credit_score": 668,
    }
    return evaluate(get_pack(), Inputs(**{**base, **changes}))


def _status(result: Evaluation, rule_id: str) -> str | None:
    return next((r.status for r in result.results if r.rule_id == rule_id), None)


def test_a_document_older_than_its_limit_cannot_be_relied_on() -> None:
    dates = (
        ("pay_stub", "2026-10-23"),  # 45 days: the last day that counts
        ("proof_of_address", "2026-09-07"),  # 91 days
        ("job_letter", None),  # no date could be read
        ("bank_statement", "2026-11-30"),
    )
    result = _evaluate(document_dates=dates)
    assert _status(result, "R-DOC-PAYSLIP") == WITHIN
    assert _status(result, "R-DOC-ADDRESS") == CANNOT_CHECK
    assert _status(result, "R-DOC-LETTER") == CANNOT_CHECK
    assert _status(result, "R-DOC-STATEMENT") == WITHIN
    assert result.lane.value == "information_missing"


def test_an_expired_identity_document_cannot_be_relied_on() -> None:
    assert _status(_evaluate(id_expires_on=date(2026, 12, 6)), "R-ID-EXPIRY") == CANNOT_CHECK
    assert _status(_evaluate(id_expires_on=ON), "R-ID-EXPIRY") == WITHIN
    assert _status(_evaluate(), "R-ID-EXPIRY") is None  # none printed


def test_debts_the_loan_pays_off_are_taken_out_of_the_sums() -> None:
    result = _evaluate(
        settled_payments=Decimal("900"),
        settled_balance=Decimal("9500"),
        settled_unsecured=Decimal("9500"),
    )
    assert result.figure("debt_payments_counted") == Decimal("210")
    assert result.figure("unsecured_exposure") == Decimal("19200")
    assert result.figure("residual_income") == Decimal("1375.98")
    assert _status(result, "R-EXPOSURE") == WITHIN


def test_debts_larger_than_the_loan_are_all_still_counted() -> None:
    result = _evaluate(
        amount=Decimal("5000"),
        settled_payments=Decimal("900"),
        settled_balance=Decimal("9500"),
        settled_unsecured=Decimal("9500"),
    )
    assert result.figure("debt_payments_counted") is None
    assert result.figure("unsecured_exposure") == Decimal("18700")
    assert _status(result, "R-SETTLE") == "review"


def test_a_problem_with_existing_borrowing_needs_an_exception() -> None:
    result = _evaluate(checks=(("existing_exposure", "issue_found"),))
    assert "R-EXISTING" in [r.rule_id for r in result.needing_exception]
    # Other income is not something every file has to have checked.
    assert "other_income" not in result.pending_checks


def test_a_passport_without_a_readable_expiry_cannot_be_relied_on() -> None:
    assert _status(_evaluate(passport_undated=True), "R-ID-EXPIRY") == CANNOT_CHECK


def test_a_document_dated_after_the_application_says_so() -> None:
    result = _evaluate(document_dates=(("pay_stub", "2026-12-12"),))
    detail = next(r.detail for r in result.results if r.rule_id == "R-DOC-PAYSLIP")
    assert "after the application was made" in detail and "-5" not in detail
