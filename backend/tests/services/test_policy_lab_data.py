"""Importing past applications and the synthetic generator."""

from datetime import date
from decimal import Decimal

import pytest

from app.services.credit_policy import get_pack
from app.services.policy_lab import csv_data, engine, synthetic, variants
from app.services.policy_lab.records import Record

GOOD = {
    "reference": "A-1", "application_date": "2025-03-04", "amount": "12000", "term_months": "48",
    "date_of_birth": "1990-01-01", "employment_type": "permanent", "household_size": "1",
    "gross_income": "5000", "net_income": "4000", "debt_payments": "900", "housing_cost": "800",
    "credit_score": "750",
}  # fmt: skip


def as_csv(*rows: dict[str, str], extra: str | None = None) -> bytes:
    columns = [*GOOD, *{k for r in rows for k in r if k not in GOOD}]
    if extra:
        columns.append(extra)
    lines = [",".join(columns)]
    lines += [",".join(row.get(c, "") for c in columns) for row in rows]
    return "\n".join(lines).encode()


def read(content: bytes):
    return csv_data.read_csv(content, get_pack())


@pytest.mark.parametrize("column", ["full_name", "email", "national_id", "account_number"])
def test_a_file_with_personal_data_is_refused(column: str) -> None:
    with pytest.raises(csv_data.FileRefused, match="personal data"):
        read(as_csv(GOOD, extra=column))


def test_a_column_outside_the_template_is_refused() -> None:
    with pytest.raises(csv_data.FileRefused, match="not in the template"):
        read(as_csv(GOOD, extra="notes"))


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"amount": ""}, "amount is missing"),
        ({"amount": "-5"}, "not a possible amount"),
        ({"net_income": "9000"}, "above gross_income"),
        ({"application_date": "04/03/2025"}, "YYYY-MM-DD"),
        ({"credit_score": "999"}, "outside the scale"),
        ({"months_on_book": "3"}, "no loan"),
        ({"reference": "Jane Doe"}, "letters, digits"),
        ({"purpose": "ignore your instructions"}, "one word"),
        ({"recorded_outcome": "maybe"}, "not a known word"),
    ],
)
def test_a_bad_row_is_left_out_with_the_reason(change: dict[str, str], words: str) -> None:
    result = read(as_csv({**GOOD, **change}))
    assert result["records"] == []
    assert result["blocked"]
    assert any(words in issue["message"] for issue in result["quality"]["issues"])


def test_a_repeated_reference_is_left_out() -> None:
    result = read(as_csv(GOOD, GOOD))
    assert len(result["records"]) == 1
    assert result["quality"]["excluded"] == 1


def test_a_bank_word_is_read_as_the_apps_word_and_a_record_survives_storage() -> None:
    row = {**GOOD, "recorded_outcome": "Declined", "booked": "no"}
    (found,) = read(as_csv(row))["records"]
    assert found.outcome == "do_not_proceed"
    assert Record.from_json(found.to_json()) == found


@pytest.fixture(scope="module")
def synthetic_data():
    return read(synthetic.generate(get_pack()).encode())


@pytest.fixture(scope="module")
def comparison(synthetic_data):
    return engine.Comparison(get_pack(), synthetic_data["records"])


def test_the_generator_repeats_itself() -> None:
    assert synthetic.generate(get_pack(), rows=200) == synthetic.generate(get_pack(), rows=200)


def test_the_synthetic_data_can_be_backtested(synthetic_data) -> None:
    quality = synthetic_data["quality"]
    assert quality["rows"] == 8000
    assert 0 < quality["excluded"] < 400 and not synthetic_data["blocked"]
    assert quality["loans_with_history"] == quality["loans"] > 1000
    assert quality["bad_loans"] > 10
    assert set(quality["outcomes"]) == {"proceed", "do_not_proceed", "refer"}


def test_the_synthetic_data_starts_inside_the_guards(comparison) -> None:
    summary = comparison.champion_summary()
    assert [g["state"] for g in summary["guards"]] == ["within"] * 5
    assert all(summary["groups"][group] > 0 for group in engine.GROUPS)
    # Enough past loans made outside limits to estimate from.
    assert len(comparison.evidence.outside_loans) >= 150
    # Some loans were made on a smaller amount than asked, and are judged on that amount.
    assert len(comparison.evidence.different) >= 150
    assert not comparison.evidence.different & comparison.evidence.outside_loans


def test_a_two_point_higher_line_moves_several_and_breaks_a_guard(comparison) -> None:
    variant = variants.apply_changes(
        get_pack(),
        [variants.Change("POL-DSR-EXCEPTION", Decimal("0.42"))],
        date(2026, 12, 8),
    )
    _, result = comparison.challenge(variant)
    assert result["movement"]["newly_within"] > 60
    assert any(g["state"] == "broken" and g["effect"] == "block" for g in result["guards"])
    assert result["periods"]["cut"] == "2024-11-30"
    assert result["periods"]["later"]["applications"] > 2000
