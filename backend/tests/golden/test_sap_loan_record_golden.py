"""Golden figures for a servicing record built from SAP (D2). Pure ``Decimal``: no database.

The worked loan is the SAP data model's sample: 300,000.00 at 6.5% over 360 months, payment
1,896.20, first installment 2026-12-01; after installment 1 the closing balance is 299,728.80. The
figures come from code with their working (rule 1); where SAP holds too little the derivation
refuses instead of inventing a zero. Wording rule: nothing here says approve, deny, offer, eligible
or qualifies.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.services.analysis_config import Setting
from app.services.sap_sync.loan_record import (
    LoanInputs,
    SapDataIncomplete,
    add_months,
    derive,
    get_config,
)

CONFIG = get_config()
BEFORE_FIRST = date(2026, 11, 30)


def _inputs(**changes: object) -> LoanInputs:
    base = LoanInputs(
        loan_id=uuid.UUID(int=1),
        contract_number="MTG0000000001",
        currency="USD",
        disbursed=Decimal("300000.00"),
        repaid=Decimal("0"),
        stored_current_amount=Decimal("300000.00"),
        monthly_payment=Decimal("1896.20"),
        first_due=date(2026, 12, 1),
        pay_day=1,
        unposted=(),
        has_installment_records=False,
        source_key={"ranl": "MTG0000000001"},
    )
    return LoanInputs(**{**base.__dict__, **changes})  # type: ignore[arg-type]


def test_the_sample_loan_before_its_first_installment_owes_nothing_past_due() -> None:
    record = derive(_inputs(), BEFORE_FIRST, CONFIG)
    assert record.unpaid_balance == Decimal("300000.00")
    assert (record.monthly_payment, record.escrow, record.principal_interest) == (
        Decimal("1896.20"),
        Decimal("0.00"),
        Decimal("1896.20"),
    )
    assert record.next_due_date == date(2026, 12, 1)
    assert (record.months_delinquent, record.arrears_amount) == (0, Decimal("0.00"))
    assert record.working["unpaid_balance"] == (
        "disbursed 300,000.00 - principal repaid 0.00 = 300,000.00"
    )
    assert (
        record.working["arrears_amount"]
        == "0.00: the first installment is not due until 2026-12-01"
    )
    assert record.figures()["next_due_date"] == "2026-12-01"


def test_after_installment_one_is_paid_the_balance_is_the_sample_schedules_closing_balance() -> (
    None
):
    record = derive(
        _inputs(repaid=Decimal("271.20"), has_installment_records=True), date(2026, 12, 2), CONFIG
    )
    assert record.unpaid_balance == Decimal(
        "299728.80"
    )  # the data model's installment 1 closing balance
    assert record.working["unpaid_balance"] == (
        "disbursed 300,000.00 - principal repaid 271.20 = 299,728.80"
    )
    assert record.next_due_date == date(2027, 1, 1)  # rolled on one month, on the payment day


def test_unposted_installments_past_due_are_the_arrears_and_their_months_the_delinquency() -> None:
    december = (date(2026, 12, 1), Decimal("1625.00")), (date(2026, 12, 1), Decimal("271.20"))
    january = (date(2027, 1, 1), Decimal("1623.53")), (date(2027, 1, 1), Decimal("272.67"))
    inputs = _inputs(unposted=december + january, has_installment_records=True)
    record = derive(inputs, date(2027, 1, 15), CONFIG)
    assert record.arrears_amount == Decimal("3792.40")  # 1,625.00 + 271.20 + 1,623.53 + 272.67
    assert record.months_delinquent == 2
    assert record.next_due_date == date(
        2027, 2, 1
    )  # nothing planned ahead: rolled from the first date
    assert record.working["arrears_amount"] == (
        "4 planned installments past due and not posted as of 2027-01-15: 3,792.40"
    )
    assert record.working["months_delinquent"] == "2 distinct months with an unposted installment"


def test_the_next_due_date_is_the_earliest_planned_installment_not_yet_posted() -> None:
    planned = ((date(2027, 1, 1), Decimal("1896.20")), (date(2027, 2, 1), Decimal("1896.20")))
    record = derive(
        _inputs(unposted=planned, has_installment_records=True), date(2026, 12, 20), CONFIG
    )
    assert record.next_due_date == date(2027, 1, 1)
    assert record.working["next_due_date"] == "the earliest planned installment not yet posted"
    assert record.arrears_amount == Decimal("0.00")  # these are ahead, not past due


def test_an_installment_already_due_with_no_installment_or_payment_records_is_refused() -> None:
    """A zero would look like "paid up" when SAP simply has nothing to say about payments."""
    with pytest.raises(SapDataIncomplete, match="first installment was due 2026-12-01"):
        derive(_inputs(), date(2026, 12, 15), CONFIG)


def test_with_no_posted_disbursement_the_stored_current_loan_amount_is_used_and_says_so() -> None:
    record = derive(_inputs(disbursed=Decimal("0")), BEFORE_FIRST, CONFIG)
    assert record.unpaid_balance == Decimal("300000.00")
    assert record.working["unpaid_balance"].startswith("no posted disbursement in SAP")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"disbursed": Decimal("0"), "stored_current_amount": None}, "no disbursement"),
        (
            {"repaid": Decimal("300000.01"), "has_installment_records": True},
            "more than was disbursed",
        ),
        ({"monthly_payment": None}, "no monthly payment"),
        ({"first_due": None}, "no installment date"),
    ],
)
def test_what_sap_does_not_hold_is_named_instead_of_guessed(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(SapDataIncomplete, match=message):
        derive(_inputs(**changes), BEFORE_FIRST, CONFIG)


def test_the_escrow_setting_comes_out_of_the_payment() -> None:
    escrow = Setting[Decimal](value=Decimal("420.00"), label="illustrative", source="test")
    config = CONFIG.model_copy(update={"escrow_amount": escrow})
    record = derive(_inputs(), BEFORE_FIRST, config)
    assert (record.escrow, record.principal_interest) == (Decimal("420.00"), Decimal("1476.20"))
    too_big = Setting[Decimal](value=Decimal("2000.00"), label="illustrative", source="test")
    with pytest.raises(SapDataIncomplete, match="escrow amount is more than"):
        derive(_inputs(), BEFORE_FIRST, CONFIG.model_copy(update={"escrow_amount": too_big}))


def test_amounts_are_rounded_half_up_to_the_cent() -> None:
    record = derive(_inputs(monthly_payment=Decimal("1896.205")), BEFORE_FIRST, CONFIG)
    assert record.monthly_payment == Decimal("1896.21")


def test_months_are_added_on_the_payment_day_and_clamped_to_the_month_end() -> None:
    assert add_months(date(2026, 12, 1), 1, 1) == date(2027, 1, 1)
    assert add_months(date(2027, 1, 31), 1, 31) == date(2027, 2, 28)
    assert add_months(date(2027, 12, 31), 2, 31) == date(2028, 2, 29)  # a leap year
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


def test_the_rules_are_labelled_illustrative_with_a_source_for_every_setting() -> None:
    assert CONFIG.label == "illustrative" and CONFIG.version
    for setting in (
        CONFIG.disbursement_flow_types,
        CONFIG.principal_repayment_flow_types,
        CONFIG.installment_flow_types,
        CONFIG.escrow_amount,
        CONFIG.investor_label,
    ):
        assert setting.label == "illustrative" and setting.source  # rule 4
    assert isinstance(CONFIG.escrow_amount.value, Decimal)  # an exact string, never a float


def test_the_working_never_says_approve_deny_offer_eligible_or_qualifies() -> None:
    planned = ((date(2026, 12, 1), Decimal("1896.20")),)
    for inputs, reference in (
        (_inputs(), BEFORE_FIRST),
        (_inputs(unposted=planned, has_installment_records=True), date(2027, 1, 15)),
    ):
        text = " ".join(derive(inputs, reference, CONFIG).working.values())
        assert not re.search(r"approv|deny|denied|offer|eligib|qualif", text, re.IGNORECASE)
