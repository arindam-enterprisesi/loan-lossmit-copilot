"""C6: every table that holds money says what currency it is in (migration 0025).

Money is ``NUMERIC(14,2)``. A test finds those columns in the real schema, so a future money column
cannot be added without a currency on its table.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error

# Tables whose money is described some other way.
EXEMPT = {
    "calculations",  # value is NUMERIC(20,6), described by its `unit`
}


async def _money_tables(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(
        sa.text(
            "SELECT DISTINCT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND data_type = 'numeric' "
            "AND numeric_precision = 14 AND numeric_scale = 2"
        )
    )
    return {r[0] for r in rows} - EXEMPT


async def test_every_table_with_a_money_column_has_a_currency_code(conn: AsyncConnection) -> None:
    tables = await _money_tables(conn)
    assert tables, "no money tables found"
    rows = await conn.execute(
        sa.text(
            "SELECT table_name, data_type, character_maximum_length, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'currency_code'"
        )
    )
    found = {r.table_name: r for r in rows}
    assert tables <= set(found), f"missing currency_code: {sorted(tables - set(found))}"
    for table in tables:
        row = found[table]
        assert (row.data_type, row.character_maximum_length, row.is_nullable) == (
            "character varying",
            3,
            "NO",
        ), table
        if table != "loan_financial_snapshots":  # a snapshot must state its currency: no default
            assert "USD" in row.column_default, table


async def test_a_currency_code_is_three_capital_letters_and_defaults_to_usd(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    insert = (
        "INSERT INTO loan_scenarios (case_id, purpose, occupancy, property_value, loan_amount, "
        "proposed_housing_payment, funds_to_close {extra}) "
        "VALUES (:c, 'purchase', 'primary', 400000, 300000, 2000, 10000 {value})"
    )
    await conn.execute(sa.text(insert.format(extra="", value="")), {"c": case_id})
    row = (await conn.execute(sa.text("SELECT currency_code FROM loan_scenarios"))).one()
    assert row.currency_code == "USD"  # the default

    await conn.execute(sa.text("DELETE FROM loan_scenarios"))
    sql = insert.format(extra=", currency_code", value=", :cc")
    await conn.execute(sa.text(sql), {"c": case_id, "cc": "EUR"})
    await conn.execute(sa.text("DELETE FROM loan_scenarios"))
    for bad in ("usd", "US", "USDD", "U$D", ""):
        # Same case each time, so only the currency can be what makes it fail.
        await expect_db_error(conn, sql, c=case_id, cc=bad)
