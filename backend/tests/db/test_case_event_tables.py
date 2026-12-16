"""The recorded case dates' table (migration 0037).

Each kind of date on a case is one chain: a first row, then corrections that each name the row they
replace. The row nothing replaces is the current one, and earlier rows stay (rule 6).
"""

from __future__ import annotations

import uuid
from datetime import date

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.enums import CaseEventKind
from tests.db.conftest import expect_db_error
from tests.db.test_row_level_security import _as_ordinary_role, _as_tenant, _case, _tenant

EVENT = (
    "INSERT INTO case_events (case_id, kind, event_date, supersedes_id, reason, recorded_by) "
    "VALUES (:c, :k, :d, :s, :r, :u) RETURNING id"
)
RECEIVED = "application_received"


def _values(case: uuid.UUID, user: uuid.UUID, **change: object) -> dict[str, object]:
    values: dict[str, object] = {
        "c": case,
        "k": RECEIVED,
        "d": date(2026, 10, 14),
        "s": None,
        "r": None,
        "u": user,
    }
    return {**values, **change}


def test_the_kinds_of_case_event() -> None:
    assert [k.value for k in CaseEventKind] == [
        "application_received",
        "application_complete",
        "earliest_unpaid_due_date",
        "foreclosure_sale_date",
        "first_foreclosure_filing",
    ]


async def test_a_kind_has_one_chain_and_a_row_is_corrected_once(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    first = (await conn.execute(sa.text(EVENT), _values(case_id, user_id))).scalar_one()

    # A second first row, an unknown kind, no date.
    for change in ({}, {"k": "approval"}, {"k": "application_complete", "d": None}):
        await expect_db_error(conn, EVENT, **_values(case_id, user_id, **change))
    corrected = _values(case_id, user_id, s=first, r="typed wrongly", d=date(2026, 10, 13))
    await conn.execute(sa.text(EVENT), corrected)
    await expect_db_error(conn, EVENT, **corrected)
    await conn.execute(sa.text(EVENT), _values(case_id, user_id, k="application_complete"))

    assert await conn.scalar(sa.text("SELECT count(*) FROM case_events")) == 3


async def test_a_correction_needs_a_reason(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    first = (await conn.execute(sa.text(EVENT), _values(case_id, user_id))).scalar_one()

    for reason in (None, "  "):
        await expect_db_error(conn, EVENT, **_values(case_id, user_id, s=first, r=reason))


async def test_an_event_takes_its_cases_tenant_and_is_hidden_from_another(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    mine, other = await _tenant(conn, "A"), await _tenant(conn, "B")
    case = await _case(conn, user_id, "LP-9001", mine)
    await conn.execute(sa.text(EVENT), _values(case, user_id))
    assert await conn.scalar(sa.text("SELECT tenant_id FROM case_events")) == mine

    await _as_ordinary_role(conn)
    await _as_tenant(conn, other)
    assert await conn.scalar(sa.text("SELECT count(*) FROM case_events")) == 0
