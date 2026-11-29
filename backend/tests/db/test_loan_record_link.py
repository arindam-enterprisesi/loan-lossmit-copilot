"""C12: a loan record links to the canonical loan and can come from the SAP replica (0027)."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error, insert_case

INSERT = (
    "INSERT INTO loan_records (case_id, loan_id, investor, unpaid_balance, monthly_payment, "
    "principal_interest, escrow, next_due_date, months_delinquent, arrears_amount, source, "
    "common_loan_id) VALUES (:c, '8800412271', 'Sample Investor A', 212400, 1720, 1300, 420, "
    "'2026-11-01', 3, 5160, :s, :l)"
)


async def _loan(conn: AsyncConnection) -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO loans (display_ref) VALUES ('L1') RETURNING id")
    )
    return result.scalar_one()


async def test_a_loan_record_without_a_link_is_still_a_synthetic_record(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    await conn.execute(
        sa.text(
            "INSERT INTO loan_records (case_id, loan_id, investor, unpaid_balance, "
            "monthly_payment, principal_interest, escrow, next_due_date, months_delinquent, "
            "arrears_amount) VALUES (:c, 'X', 'I', 1, 1, 1, 0, '2026-11-01', 0, 0)"
        ),
        {"c": case_id},
    )
    row = (await conn.execute(sa.text("SELECT source, common_loan_id FROM loan_records"))).one()
    assert (row.source, row.common_loan_id) == ("synthetic", None)


async def test_a_record_can_come_from_the_sap_replica_and_point_at_its_loan(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    loan = await _loan(conn)
    await conn.execute(sa.text(INSERT), {"c": case_id, "s": "sap_replica", "l": loan})
    row = (await conn.execute(sa.text("SELECT source, common_loan_id FROM loan_records"))).one()
    assert (row.source, row.common_loan_id) == ("sap_replica", loan)


async def test_only_known_sources_and_real_loans_are_accepted(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    loan = await _loan(conn)
    await expect_db_error(conn, INSERT, c=case_id, s="servicer", l=loan)  # still not a source
    await expect_db_error(conn, INSERT, c=case_id, s="sap_replica", l=uuid.uuid4())  # no such loan


async def test_a_loan_with_a_record_cannot_be_deleted_and_two_cases_can_share_a_loan(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    loan = await _loan(conn)
    await conn.execute(sa.text(INSERT), {"c": case_id, "s": "sap_replica", "l": loan})
    await expect_db_error(conn, "DELETE FROM loans WHERE id = :l", l=loan)
    second = await insert_case(conn, user_id, pillar="loss_mitigation")
    await conn.execute(sa.text(INSERT), {"c": second, "s": "sap_replica", "l": loan})  # same loan
    count = (await conn.execute(sa.text("SELECT count(*) FROM loan_records"))).scalar_one()
    assert count == 2
