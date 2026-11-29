"""C8: where a record came from and whether a person has checked it (migration 0031).

Eight source-derived tables gain optional provenance columns. They change nothing for existing rows;
the SAP sync and the review screens fill them. A person's check is a record that someone looked, not
a decision.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error

TABLES = (
    "fields",
    "transactions",
    "income_components",
    "obligations",
    "credit_scores",
    "tradelines",
    "credit_inquiries",
    "loan_records",
)
COLUMNS = {
    "source_system",
    "source_table",
    "source_record_key",
    "verified_at",
    "verified_by",
    "confidence_score",
    "record_version",
}
CHECKED_AT = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)


async def test_every_source_derived_table_has_the_provenance_columns(conn: AsyncConnection) -> None:
    for table in TABLES:
        rows = await conn.execute(
            sa.text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": table},
        )
        found = {r.column_name: r.is_nullable for r in rows}
        assert set(found) >= COLUMNS, table
        # Optional, except the revision counter (which defaults to 1).
        assert {c for c in COLUMNS if found[c] == "NO"} == {"record_version"}, table


async def _loan_record(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO loan_records (case_id, loan_id, investor, unpaid_balance, "
            "monthly_payment, principal_interest, escrow, next_due_date, months_delinquent, "
            "arrears_amount) VALUES (:c, 'X', 'I', 1, 1, 1, 0, '2026-11-01', 0, 0) RETURNING id"
        ),
        {"c": case_id},
    )
    return result.scalar_one()


async def test_a_record_starts_unverified_at_version_one(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    record = await _loan_record(conn, case_id)
    row = (
        await conn.execute(
            sa.text(
                "SELECT record_version, source_system, verified_at, verified_by, confidence_score "
                "FROM loan_records WHERE id = :i"
            ),
            {"i": record},
        )
    ).one()
    assert tuple(row) == (1, None, None, None, None)


async def test_the_provenance_rules_hold_on_a_table(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    record = await _loan_record(conn, case_id)
    update = "UPDATE loan_records SET {set} WHERE id = :i"
    # Where it came from, with the source's own key as a JSON object.
    key = json.dumps({"bukrs": "1000", "ranl": "MTG0000000001"})
    await conn.execute(
        sa.text(
            update.format(
                set="source_system = 'sap-demo', source_table = 'VDARL', "
                "source_record_key = CAST(:k AS jsonb)"
            )
        ),
        {"i": record, "k": key},
    )
    await expect_db_error(
        conn, update.format(set="source_record_key = CAST('[1]' AS jsonb)"), i=record
    )
    # Confidence is between 0 and 1.
    await conn.execute(
        sa.text(update.format(set="confidence_score = :s")),
        {"i": record, "s": Decimal("0.9150")},
    )
    for bad in (Decimal("-0.0001"), Decimal("1.0001")):
        await expect_db_error(conn, update.format(set="confidence_score = :s"), i=record, s=bad)
    # The revision counter starts at 1.
    await expect_db_error(conn, update.format(set="record_version = 0"), i=record)
    await conn.execute(sa.text(update.format(set="record_version = 2")), {"i": record})
    # A check names who and when, both or neither.
    await expect_db_error(conn, update.format(set="verified_by = :u"), i=record, u=user_id)
    await expect_db_error(conn, update.format(set="verified_at = :t"), i=record, t=CHECKED_AT)
    await conn.execute(
        sa.text(update.format(set="verified_by = :u, verified_at = :t")),
        {"i": record, "u": user_id, "t": CHECKED_AT},
    )
    await expect_db_error(  # and the person must exist
        conn,
        update.format(set="verified_by = :u, verified_at = :t"),
        i=record,
        u=uuid.uuid4(),
        t=CHECKED_AT,
    )
