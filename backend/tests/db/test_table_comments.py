"""C13: the copilot's look-alikes of SAP tables say what they are (migration 0028)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection


async def _comment(conn: AsyncConnection, table: str) -> str | None:
    row = await conn.execute(
        sa.text("SELECT obj_description(CAST(:t AS regclass), 'pg_class')"),
        {"t": f"public.{table}"},
    )
    return row.scalar_one()


async def test_transactions_say_they_are_bank_statement_lines_not_sap_loan_transactions(
    conn: AsyncConnection,
) -> None:
    comment = await _comment(conn, "transactions") or ""
    assert "Bank statement lines" in comment
    assert "sap.vdbepp" in comment and "sap.vdbepi" in comment


async def test_review_conditions_say_they_are_not_sap_contract_conditions(
    conn: AsyncConnection,
) -> None:
    comment = await _comment(conn, "review_conditions") or ""
    assert "reviewing a report" in comment
    assert "sap.vzzkoko" in comment
