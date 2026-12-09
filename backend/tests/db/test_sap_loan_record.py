"""Building a case's servicing record from the SAP replica (D2), on the real schema.

SAP rows are put in by hand and linked with the mapper, as the real flow does. Covered: a record is
created with its figures, provenance and working; a rerun changes nothing; a refresh keeps the old
values in the audit event and counts the revision; a simulated record or another loan is never
replaced silently; too little in SAP builds nothing; and the recommendation names the record's
source honestly.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import LoanRecordSource, Role
from app.services.recommendation_runs import _from_record
from app.services.sap_sync.loan_record import (
    RecordConflict,
    SapDataIncomplete,
    build_loan_record,
)
from app.services.sap_sync.mapper import map_sap_to_common
from app.services.security import CurrentUser
from tests.db.conftest import insert_case
from tests.db.test_sap_mapper import TODAY, _loan, _one, _partner, _rows, _sap

REFERENCE = date(2026, 11, 30)  # the day before the first installment is due


async def _posted(
    session: AsyncSession, ranl: str = "MTG0000000001", *, sbewart: str, amount: str, doc: str
) -> None:
    await _sap(session, "vdbeki", mandt="100", bukrs="1000", rbelkpfd=doc, ranl=ranl, sstorno="")
    await _sap(
        session,
        "vdbepi",
        mandt="100",
        bukrs="1000",
        rbelkpfd=doc,
        rposnr="001",
        sbewart=sbewart,
        ssign="-" if sbewart == "ZDSB" else "+",
        bbwhr=Decimal(amount),
    )


async def _sap_loan(session: AsyncSession, ranl: str = "MTG0000000001") -> uuid.UUID:
    """A mapped SAP loan with its disbursement and conditions; returns the canonical loan id."""
    if not await _one(session, "SELECT count(*) FROM sap.but000"):
        await _partner(session)  # one borrower, shared by the test's loans
    await _loan(session, ranl)
    await session.execute(
        sa.text(
            "UPDATE sap.vzzkoko SET date_first_rate = :d, day_of_payment = '01' WHERE rkey1 = :r"
        ),
        {"d": date(2026, 12, 1), "r": ranl},
    )
    await _posted(session, ranl, sbewart="ZDSB", amount="300000.00", doc=f"1{ranl[-9:]}")
    await map_sap_to_common(session, today=TODAY)
    return await _one(
        session, "SELECT loan_id FROM loan_source_links WHERE sap_loan_number = :r", r=ranl
    )


async def _case(
    session: AsyncSession, user_id: uuid.UUID, reference: date = REFERENCE
) -> uuid.UUID:
    case = await insert_case(await session.connection(), user_id, pillar="loss_mitigation")
    await session.execute(
        sa.text("UPDATE cases SET reference_date = :d WHERE id = :c"), {"d": reference, "c": case}
    )
    return case


def _user(user_id: uuid.UUID) -> CurrentUser:
    return CurrentUser(id=str(user_id), name="Test User", role=Role.LOSS_MITIGATION)


async def test_a_record_is_built_with_its_figures_provenance_and_working(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(session, user_id)
    result = await build_loan_record(session, case, loan, actor=_user(user_id))
    assert result.status == "created"
    row = (await _rows(session, "SELECT * FROM loan_records WHERE case_id = :c", c=case))[
        0
    ]._mapping
    assert (row["unpaid_balance"], row["monthly_payment"]) == (
        Decimal("300000.00"),
        Decimal("1896.20"),
    )
    assert (row["principal_interest"], row["escrow"]) == (Decimal("1896.20"), Decimal("0.00"))
    assert row["next_due_date"] == date(2026, 12, 1)
    assert (row["months_delinquent"], row["arrears_amount"]) == (0, Decimal("0.00"))
    assert (row["loan_id"], row["common_loan_id"], row["currency_code"]) == (
        "MTG0000000001",
        loan,
        "USD",
    )
    assert row["source"] == "sap_replica"
    assert (row["source_system"], row["source_table"]) == ("sap-replica", "VDARL")
    provenance = row["source_record_key"]
    assert provenance["ranl"] == "MTG0000000001" and provenance["bukrs"] == "1000"
    assert provenance["rules"].startswith("sap_loan_record@")
    assert provenance["reference_date"] == "2026-11-30"
    assert provenance["working"]["unpaid_balance"].startswith("disbursed 300,000.00")
    assert row["record_version"] == 1 and row["verified_by"] is None  # nobody has checked it yet
    # The case now points at the loan as its primary loan.
    assert (
        await _one(
            session,
            "SELECT loan_id FROM case_loans WHERE case_id = :c AND relationship_type = 'primary'",
            c=case,
        )
        == loan
    )


async def test_building_again_with_nothing_new_changes_nothing(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(session, user_id)
    await build_loan_record(session, case, loan, actor=_user(user_id))
    events = await _one(session, "SELECT count(*) FROM audit_events WHERE case_id = :c", c=case)
    again = await build_loan_record(session, case, loan, actor=_user(user_id))
    assert again.status == "unchanged" and again.record.record_version == 1
    assert (
        await _one(session, "SELECT count(*) FROM audit_events WHERE case_id = :c", c=case)
        == events
    )


async def test_a_refresh_keeps_the_old_values_in_the_audit_event_and_counts_the_revision(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(session, user_id)
    await build_loan_record(session, case, loan, actor=_user(user_id))
    # Principal was repaid (a posted ZPRN item): the balance moves.
    await _posted(session, sbewart="ZPRN", amount="271.20", doc="0000100002")
    result = await build_loan_record(
        session, case, loan, actor=_user(user_id), reference_date=date(2026, 11, 30)
    )
    assert result.status == "updated" and result.record.record_version == 2
    assert result.record.unpaid_balance == Decimal("299728.80")
    event = (
        await _rows(
            session,
            "SELECT action, before, after, role FROM audit_events "
            "WHERE case_id = :c AND action = 'loan_record.refreshed_from_sap'",
            c=case,
        )
    )[0]
    assert event.before["unpaid_balance"] == "300000.00"  # the earlier value is kept (rule 6)
    assert event.after["unpaid_balance"] == "299728.80"
    assert event.role == "loss_mitigation"


async def test_a_system_run_is_audited_as_the_system(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(session, user_id)
    await build_loan_record(session, case, loan)  # no user: a job or a command
    event = (
        await _rows(
            session,
            "SELECT actor_id, role, action FROM audit_events WHERE case_id = :c "
            "AND action = 'loan_record.built_from_sap'",
            c=case,
        )
    )[0]
    assert (event.actor_id, event.role) == (None, "system")


async def test_a_simulated_record_is_never_replaced_silently(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(session, user_id)
    await session.execute(
        sa.text(
            "INSERT INTO loan_records (case_id, loan_id, investor, unpaid_balance, "
            "monthly_payment, principal_interest, escrow, next_due_date, months_delinquent, "
            "arrears_amount) "
            "VALUES (:c, '8800412271', 'Sample Investor A', 212400, 1720, 1300, 420, "
            "'2026-11-01', 3, 5160)"
        ),
        {"c": case},
    )
    with pytest.raises(RecordConflict, match="simulated servicing record"):
        await build_loan_record(session, case, loan)
    row = (await _rows(session, "SELECT source, unpaid_balance FROM loan_records"))[0]
    assert (row.source, row.unpaid_balance) == ("synthetic", Decimal("212400.00"))


async def test_a_case_with_another_primary_loan_is_not_pointed_at_a_second_one(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    first = await _sap_loan(session)
    second = await _sap_loan(session, "MTG0000000002")
    case = await _case(session, user_id)
    await build_loan_record(session, case, first)
    with pytest.raises(RecordConflict, match="different loan"):
        await build_loan_record(session, case, second)


async def test_too_little_in_sap_builds_nothing_and_says_why(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    loan = await _sap_loan(session)
    case = await _case(
        session, user_id, reference=date(2026, 12, 15)
    )  # the first installment is past
    with pytest.raises(SapDataIncomplete, match="no installment or payment records"):
        await build_loan_record(session, case, loan)
    assert await _one(session, "SELECT count(*) FROM loan_records") == 0
    assert await _one(session, "SELECT count(*) FROM case_loans") == 0  # nothing half-written


async def test_a_loan_that_is_not_from_sap_cannot_be_built(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    case = await _case(session, user_id)
    loan = await _one(session, "INSERT INTO loans (display_ref) VALUES ('X') RETURNING id")
    with pytest.raises(SapDataIncomplete, match="no SAP source link"):
        await build_loan_record(session, case, loan)


async def test_the_recommendation_names_the_records_source_honestly() -> None:
    def record(source: LoanRecordSource) -> Any:
        return SimpleNamespace(id=uuid.uuid4(), source=source, unpaid_balance=Decimal("1.00"))

    synthetic = _from_record(record(LoanRecordSource.SYNTHETIC), "unpaid_balance")
    from_sap = _from_record(record(LoanRecordSource.SAP_REPLICA), "unpaid_balance")
    assert synthetic is not None and from_sap is not None
    assert synthetic.evidence[0]["label"] == "simulated servicing record"
    assert from_sap.evidence[0]["label"] == "servicing record built from the SAP replica"
