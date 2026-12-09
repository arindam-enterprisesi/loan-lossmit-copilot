"""The policy lab on ten hand-worked applications.

Every file asks for BBD 12,000 over 48 months at 7.50%: the instalment is 290.15. Gross income is
5,000, net 4,000, housing 800, one person (living costs 642.52). So with debts D the debt service
ratio is (D + 290.15) / 5,000, money left is 2,267.33 - D, and unsecured borrowing may be up to
6 x 4,000 = 24,000.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.db.enums import CheckKind, CheckResult
from app.services import personal_loan as pl
from app.services.credit_policy import get_pack
from app.services.policy_lab import engine, variants
from app.services.policy_lab.records import Record
from app.services.policy_lab.settings import get_settings

APPLIED = date(2025, 6, 2)
CLEAR = CheckResult.CLEAR.value
ALL_CLEAR = tuple((kind.value, CLEAR) for kind in pl.REQUIRED_CHECKS)


def record(number: int, debts: str, *, booked: bool = False, bad: bool = False, **changes):
    inputs = pl.Inputs(
        reference_date=APPLIED, amount=Decimal("12000"), term_months=48, purpose="vehicle",
        date_of_birth=date(1990, 1, 1), resident=True, employment_type="permanent",
        months_employed=48, household_size=1, gross_income=Decimal("5000"),
        net_income=Decimal("4000"), housing_cost=Decimal("800"), debt_payments=Decimal(debts),
        credit_score=750, checks=ALL_CLEAR,
    )  # fmt: skip
    extra = {k: changes.pop(k) for k in ("identity_check", "fraud_check") if k in changes}
    return Record(
        reference=f"T-{number:02d}",
        inputs=replace(inputs, **changes),
        identity_check=extra.get("identity_check", CLEAR),
        fraud_check=extra.get("fraud_check", CLEAR),
        booked=booked,
        months_on_book=18 if booked else None,
        worst_days_past_due_12m=(120 if bad else 0) if booked else None,
    )


RECORDS = [
    record(1, "900", booked=True),
    record(2, "1500", booked=True),
    record(3, "1750", booked=True, bad=True),  # 40.80%
    record(4, "1790"),  # 41.60%
    record(5, "1900"),  # 43.80%
    record(6, "2000"),  # 45.80%
    record(7, "900", unsecured_balance=Decimal("14000")),
    record(8, "500", credit_score=590),
    record(9, "900", fraud_check=CheckResult.ISSUE_FOUND.value),
    record(10, "900", checks=ALL_CLEAR[1:]),
]


def challenger(*changes: tuple[str, str]):
    return variants.apply_changes(
        get_pack(), [variants.Change(p, Decimal(v)) for p, v in changes], APPLIED
    )


@pytest.fixture(scope="module")
def comparison() -> engine.Comparison:
    return engine.Comparison(get_pack(), RECORDS)


def test_champion_results_are_the_hand_worked_ones(comparison: engine.Comparison) -> None:
    assert [row.group for row in comparison.rows] == [
        "clear", "review", "exception", "exception", "exception",
        "outside", "exception", "outside", "outside", "cannot_check",
    ]  # fmt: skip
    summary = comparison.champion_summary()
    assert summary["within_rate"]["value"] == "0.2000"
    assert summary["within_rate"]["working"] == "2 of 10 applications"
    assert summary["lending_volume"]["value"] == "24000"
    assert summary["median_debt_ratio"]["value"] == "0.2980"
    assert summary["median_money_left"]["value"] == "1067.33"
    assert comparison.rows[0].debt_ratio == Decimal("0.238030")
    assert summary["rules"]["R-DSR"] == {"review": 1, "exception": 3, "prohibited": 1}


def test_a_challenger_with_no_changes_moves_nothing(comparison: engine.Comparison) -> None:
    same = challenger(("POL-DSR-EXCEPTION", "0.40"))
    assert same is get_pack()
    _, result = comparison.challenge(same)
    assert result["movement"]["changed"] == 0
    assert result["movement"]["repriced"] == 0


def test_raising_the_exception_line_moves_only_ratios_between_the_two(
    comparison: engine.Comparison,
) -> None:
    rows, result = comparison.challenge(challenger(("POL-DSR-EXCEPTION", "0.42")))
    moved = [
        r.reference
        for r, a, b in zip(RECORDS, comparison.rows, rows, strict=True)
        if a.group != b.group
    ]
    assert moved == ["T-03", "T-04"]
    assert result["movement"]["newly_within"] == 2
    assert result["movement"]["no_longer_within"] == 0
    assert result["within_rate"]["value"] == "0.4000"
    assert result["lending_volume"]["value"] == "48000"


def test_the_guards_are_measured_over_the_lending_book(comparison: engine.Comparison) -> None:
    # Today's book: T-01, T-02 and the past loan made outside limits, T-03.
    today = {g["id"]: g for g in comparison.champion_summary()["guards"]}
    assert today["G-EXCEPTIONS"]["value"] == "0.3333"
    _, result = comparison.challenge(challenger(("POL-DSR-EXCEPTION", "0.42")))
    after = {g["id"]: g for g in result["guards"]}
    assert result["book_size"] == 4
    assert after["G-EXCEPTIONS"]["value"] == "0.0000"
    # T-03 and T-04 are above today's 40% line, which moving the line cannot hide.
    assert after["G-HIGH-RATIO"]["value"] == "0.5000"
    assert after["G-HIGH-RATIO"]["state"] == "broken"


def test_a_small_sample_reads_not_enough_evidence(comparison: engine.Comparison) -> None:
    summary = comparison.champion_summary()
    assert summary["risk"]["observed_bad_rate"]["value"] is None
    assert "Not enough evidence" in summary["risk"]["observed_bad_rate"]["working"]
    _, result = comparison.challenge(challenger(("POL-DSR-EXCEPTION", "0.42")))
    guard = next(g for g in result["guards"] if g["id"] == "G-BAD-RATE")
    assert guard["state"] == "not_enough_evidence"


def test_the_estimate_for_a_never_lent_application_comes_from_similar_loans() -> None:
    small = get_settings().model_copy(
        update={"risk": get_settings().risk.model_copy(update={"min_sample": 1})}
    )
    comparison = engine.Comparison(get_pack(), RECORDS, small)
    # T-04 broke the same limit as T-03, which went bad.
    assert comparison.evidence.estimates[3] == Decimal(1)
    assert comparison.champion_summary()["risk"]["observed_bad_rate"]["value"] == "0.3333"


def test_failed_or_missing_mandatory_checks_never_move(comparison: engine.Comparison) -> None:
    loose = challenger(
        ("POL-DSR-EXCEPTION", "0.45"),
        ("POL-EXPOSURE", "8"),
        ("BB-17-ELEVATED", "500"),
        ("BB-08", "100"),
    )
    rows, result = comparison.challenge(loose)
    assert rows[8].group == "outside" and "G-FRAUD" in rows[8].reasons
    assert rows[9].group == "cannot_check" and "G-NOT-RECORDED" in rows[9].reasons
    money_left = next(g for g in result["guards"] if g["id"] == "G-MONEY-LEFT")
    assert money_left["state"] == "broken"


@pytest.mark.parametrize(
    ("parameter_id", "value", "words"),
    [
        ("POL-DSR-MAX", "0.50", "mandatory"),
        ("BB-02", "16", "mandatory"),
        ("BB-23", "200", "mandatory"),
        ("RS-01", "5", "not changed in the policy lab"),
        ("POL-PORT-EXCEPTIONS", "0.5", "not changed in the policy lab"),
        ("POL-DSR-EXCEPTION", "42", "ratio"),
        ("POL-DSR-EXCEPTION", "0.50", "from 30.00% to 45.00%"),
        ("BB-17-ELEVATED", "300", "from 500 to 700"),
        ("POL-TERM-MAX", "600", "lab limit"),
        ("BB-17-ELEVATED", "690", "not below"),
        ("NOPE", "1", "no policy value"),
    ],
)
def test_a_change_the_lab_may_not_make_is_refused(
    parameter_id: str, value: str, words: str
) -> None:
    with pytest.raises(variants.ChangeError, match=words):
        challenger((parameter_id, value))


def test_a_challenger_never_changes_the_live_pack() -> None:
    before = get_pack().content_hash
    variant = challenger(("POL-DSR-EXCEPTION", "0.42"))
    assert variant.content_hash != before
    assert get_pack().content_hash == before
    assert get_pack().value("dsr_exception_above", APPLIED) == Decimal("0.40")


def test_mandatory_checks_are_the_five_in_the_design() -> None:
    nothing = replace(RECORDS[0], identity_check=None)
    assert engine.gate(nothing) == ("G-NOT-RECORDED",)
    for kind in (CheckKind.SANCTIONS_AML, CheckKind.EMPLOYER, CheckKind.EXISTING_EXPOSURE):
        checks = tuple(c for c in ALL_CLEAR if c[0] != kind.value)
        assert engine.gate(record(1, "900", checks=checks)) == ("G-NOT-RECORDED",)


def test_a_multiple_prints_without_padding_zeros() -> None:
    assert engine.shown("7.00", "multiple") == "7 times"
    assert engine.shown("6.5", "multiple") == "6.5 times"


def guard(result: dict, guard_id: str) -> dict:
    return next(g for g in result["guards"] if g["id"] == guard_id)


def test_written_limits_block_and_the_others_warn(comparison: engine.Comparison) -> None:
    found = {g["id"]: g["effect"] for g in comparison.champion_summary()["guards"]}
    assert found == {
        "G-EXCEPTIONS": "block",
        "G-ONE-REASON": "block",
        "G-HIGH-RATIO": "block",
        "G-MONEY-LEFT": "warn",
        "G-BAD-RATE": "warn",
    }


def test_a_limit_already_missed_is_not_called_within(comparison: engine.Comparison) -> None:
    # One of today's three loans was made outside limits: 33.33% against a limit of 5%.
    assert guard(comparison.champion_summary(), "G-EXCEPTIONS")["state"] == "existing_breach"


def test_every_changeable_value_has_lab_limits() -> None:
    settings = get_settings()
    changeable = {p.key for p in get_pack().parameters if settings.changeable(p.key)}
    assert changeable <= set(settings.bounds)


# T-11 asked for 24,000 and was lent 6,000 over 48 months: instalment 145.07. With debts 1,750 the
# request gives a ratio of (1,750 + 580.30) / 5,000 = 46.61% (outside policy) and the loan that was
# made (1,750 + 145.07) / 5,000 = 37.90% (for review, within limits).
REVISED = replace(
    record(11, "1750", booked=True, amount=Decimal("24000")),
    booked_amount=Decimal("6000"),
    booked_term_months=48,
)


def test_a_loan_on_smaller_terms_is_judged_on_those_terms() -> None:
    comparison = engine.Comparison(get_pack(), [*RECORDS, REVISED])
    assert comparison.rows[10].group == "outside"
    assert comparison.lent[10].group == "review"
    # It is a past loan within limits, not one made outside them.
    assert 10 not in comparison.evidence.outside_loans
    assert 10 in comparison.measures["book"].members
    assert 10 not in comparison.measures["book"].as_asked
    summary = comparison.champion_summary()
    assert summary["different_terms_count"]["value"] == "1"
    assert guard(summary, "G-EXCEPTIONS")["value"] == "0.2500"  # 1 of 4


def test_its_result_is_not_evidence_for_the_larger_request() -> None:
    small = get_settings().model_copy(
        update={"risk": get_settings().risk.model_copy(update={"min_sample": 1})}
    )
    bad_when_smaller = replace(REVISED, worst_days_past_due_12m=120)
    comparison = engine.Comparison(get_pack(), [*RECORDS, bad_when_smaller], small)
    assert comparison.evidence.estimates[10] == Decimal(1)  # the loan that was made
    # No loan has been made on terms like the request, so nothing is claimed about it.
    assert comparison.evidence.asked_estimates[10] is None


def test_the_later_period_is_the_last_twelve_months() -> None:
    def dated(number: int, day: date) -> Record:
        base = record(number, "900")
        return replace(base, inputs=replace(base.inputs, reference_date=day))

    records = [
        dated(1, date(2023, 3, 1)),
        dated(2, date(2024, 11, 30)),
        dated(3, date(2025, 11, 30)),
    ]
    assert engine.cut_date(records, 12) == date(2024, 11, 30)
    comparison = engine.Comparison(get_pack(), records)
    _, result = comparison.challenge(challenger(("POL-DSR-EXCEPTION", "0.42")))
    assert result["periods"]["earlier"]["applications"] == 2
    assert result["periods"]["later"]["applications"] == 1
    # Everything within one year: there is nothing to hold back.
    assert engine.cut_date(RECORDS, 12) is None
