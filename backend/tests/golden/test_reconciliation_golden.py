"""Golden figures for the SAP-versus-copilot comparison (the common layer, D1).

The worked example is the one in the comparison doc: SAP says the outstanding balance is 250,000.00
and the copilot's figure is 248,500.00. The difference is 1,500.00, which is outside the tolerance
(the larger of 1.00 and 0.5% of the larger figure, 1,250.00 here). Everything is ``Decimal``; no
database or model is involved. Wording rule: nothing here says approve, deny, offer, eligible or
qualifies.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from app.db.enums import ReconciliationStatus
from app.services.analysis_config import get_analysis_config
from app.services.reconciliation import Figure, compare

AS_OF = date(2026, 11, 29)
THRESHOLDS = get_analysis_config().thresholds


def _sap(value: str, currency: str = "USD", as_of: date = AS_OF) -> Figure:
    return Figure("sap-demo", Decimal(value), currency, as_of)


def _copilot(value: str, currency: str = "USD", as_of: date = AS_OF) -> Figure:
    return Figure("copilot", Decimal(value), currency, as_of)


def test_the_documents_worked_example_is_a_mismatch_of_1500() -> None:
    result = compare(_sap("250000.00"), _copilot("248500.00"), THRESHOLDS)
    assert result.status is ReconciliationStatus.MISMATCH
    assert result.details["value"] == "1500.00"
    assert result.details["tolerance"] == "1250.00"
    assert result.working == (
        "sap-demo 250,000.00 - copilot 248,500.00 = 1,500.00 USD; tolerance 1,250.00 "
        "(the larger of 1.00 and 0.5% of the larger figure); outside tolerance"
    )


def test_a_small_difference_is_within_the_tolerance() -> None:
    result = compare(_sap("250000.00"), _copilot("249000.00"), THRESHOLDS)
    assert result.status is ReconciliationStatus.MATCHED
    assert (result.details["value"], result.details["tolerance"]) == ("1000.00", "1250.00")
    assert result.working.endswith("within tolerance")


@pytest.mark.parametrize(
    ("sap", "other", "status", "difference"),
    [
        ("100.00", "100.00", ReconciliationStatus.MATCHED, "0.00"),
        ("100.00", "100.80", ReconciliationStatus.MATCHED, "0.80"),  # the 1.00 floor applies
        ("100.00", "101.00", ReconciliationStatus.MATCHED, "1.00"),  # exactly the tolerance
        ("100.00", "101.01", ReconciliationStatus.MISMATCH, "1.01"),
        ("100.01", "100.00", ReconciliationStatus.MATCHED, "0.01"),  # the order does not matter
    ],
)
def test_the_boundaries_of_the_tolerance(
    sap: str, other: str, status: ReconciliationStatus, difference: str
) -> None:
    result = compare(_sap(sap), _copilot(other), THRESHOLDS)
    assert (result.status, result.details["value"]) == (status, difference)


def test_the_arithmetic_is_exact_not_floating_point() -> None:
    # 0.1 + 0.2 is 0.30000000000000004 as a float; as Decimal it is exactly 0.30.
    result = compare(_sap("0.30"), _copilot(str(Decimal("0.10") + Decimal("0.20"))), THRESHOLDS)
    assert (result.status, result.details["value"]) == (ReconciliationStatus.MATCHED, "0.00")


def test_figures_in_different_currencies_are_not_compared() -> None:
    result = compare(_sap("250000.00", "USD"), _copilot("248500.00", "EUR"), THRESHOLDS)
    assert result.status is ReconciliationStatus.PENDING
    assert "value" not in result.details
    assert result.details["not_comparable"] == ("different currencies: sap-demo USD, copilot EUR")


def test_figures_as_of_different_dates_are_not_compared() -> None:
    result = compare(_sap("1.00"), _copilot("1.00", as_of=date(2026, 11, 1)), THRESHOLDS)
    assert result.status is ReconciliationStatus.PENDING
    assert result.details["not_comparable"] == (
        "different dates: sap-demo as of 2026-11-29, copilot as of 2026-11-01"
    )


def test_the_settings_version_and_label_are_recorded_with_the_working() -> None:
    details = compare(_sap("250000.00"), _copilot("248500.00"), THRESHOLDS).details
    assert (details["config_version"], details["config_label"]) == (
        THRESHOLDS.version,
        THRESHOLDS.label,
    )
    assert details["config_label"] == "illustrative"  # rule 4: never an unlabelled threshold


@pytest.mark.parametrize(("sap", "other"), [("250000.00", "248500.00"), ("10.00", "10.00")])
def test_the_working_never_says_approve_deny_offer_eligible_or_qualifies(
    sap: str, other: str
) -> None:
    working = compare(_sap(sap), _copilot(other), THRESHOLDS).working
    assert not re.search(r"approv|deny|denied|offer|eligib|qualif", working, re.IGNORECASE)
