"""The compliance clock's tables (migration 0038): computed items and a person's actions on them."""

from __future__ import annotations

import uuid
from datetime import date

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error
from tests.db.test_row_level_security import _as_ordinary_role, _as_tenant, _case, _tenant

ITEM = (
    "INSERT INTO timing_items (case_id, rule_id, rules_version, passage_id, due_date, "
    "not_computed_reason, working, input_fingerprint) "
    "VALUES (:c, 'a_rule', 'v1', 'p.1', :d, :n, 'w', :f) RETURNING id"
)
ACTION = (
    "INSERT INTO timing_actions (case_id, rule_id, timing_item_id, kind, step, draft_type, "
    "reason, \"by\") VALUES (:c, 'a_rule', :i, :k, :s, :t, :r, :u)"
)


def _item(case: uuid.UUID, **change: object) -> dict[str, object]:
    return {"c": case, "d": date(2026, 10, 21), "n": None, "f": "0" * 64, **change}


async def test_an_item_has_a_date_or_the_reason_it_has_none(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    await conn.execute(sa.text(ITEM), _item(case_id))
    await conn.execute(sa.text(ITEM), _item(case_id, d=None, n="nothing recorded"))

    await expect_db_error(conn, ITEM, **_item(case_id, d=None))
    await expect_db_error(conn, ITEM, **_item(case_id, n="both"))


async def test_an_action_needs_a_reason_and_names_the_step_it_overrides(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    item = (await conn.execute(sa.text(ITEM), _item(case_id))).scalar_one()
    good = {
        "c": case_id,
        "i": item,
        "k": "dealt_with",
        "s": None,
        "t": None,
        "r": "x",
        "u": user_id,
    }
    override = {**good, "k": "hold_override", "s": "release", "t": "borrower_status_update"}
    for values in (good, override, {**override, "s": "sign_off", "t": None}):
        await conn.execute(sa.text(ACTION), values)

    for values in (
        {**good, "r": " "},
        {**good, "s": "sign_off"},
        {**override, "s": None, "t": None},
        {**override, "t": None},
        {**override, "s": "sign_off"},
        {**good, "k": "approved"},
    ):
        await expect_db_error(conn, ACTION, **values)


async def test_rows_take_their_cases_tenant_and_are_hidden_from_another(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    mine, other = await _tenant(conn, "A"), await _tenant(conn, "B")
    case = await _case(conn, user_id, "LP-9001", mine)
    item = (await conn.execute(sa.text(ITEM), _item(case))).scalar_one()
    await conn.execute(
        sa.text(ACTION),
        {"c": case, "i": item, "k": "dealt_with", "s": None, "t": None, "r": "x", "u": user_id},
    )
    for table in ("timing_items", "timing_actions"):
        assert await conn.scalar(sa.text(f"SELECT tenant_id FROM {table}")) == mine

    await _as_ordinary_role(conn)
    await _as_tenant(conn, other)
    for table in ("timing_items", "timing_actions"):
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0
