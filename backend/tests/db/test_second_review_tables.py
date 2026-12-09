"""The second review's columns on ``sign_offs`` (migration 0039)."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.db.conftest import expect_db_error

RUN = "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'lm_recommendation') RETURNING id"
REPORT = (
    "INSERT INTO reports (case_id, run_id, kind, version, status, source) "
    "VALUES (:c, :r, 'lm_recommendation', 1, 'draft', 'agents') RETURNING id"
)
PLAIN = (
    "INSERT INTO sign_offs (report_id, case_id, report_version, signed_by, role) "
    "VALUES (:p, :c, 1, :u, 'loss_mitigation') RETURNING stage, outcome"
)
SIGN = (
    "INSERT INTO sign_offs (report_id, case_id, report_version, signed_by, role, stage, "
    "outcome, note) VALUES (:p, :c, 1, :u, 'loss_mitigation', :s, :o, :n)"
)


async def test_a_sign_off_is_a_first_review_unless_said_and_a_return_needs_a_note(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    run = (await conn.execute(sa.text(RUN), {"c": case_id})).scalar_one()
    report = (await conn.execute(sa.text(REPORT), {"c": case_id, "r": run})).scalar_one()
    keys = {"p": report, "c": case_id, "u": user_id}

    assert tuple((await conn.execute(sa.text(PLAIN), keys)).one()) == ("first", "reviewed")
    for stage, outcome, note in (("second", "reviewed", None), ("second", "returned", "Why.")):
        await conn.execute(sa.text(SIGN), {**keys, "s": stage, "o": outcome, "n": note})

    for stage, outcome, note in (
        ("second", "returned", None),
        ("second", "returned", " "),
        ("first", "returned", "Why."),
        ("third", "reviewed", None),
        ("second", "approved", None),
    ):
        await expect_db_error(conn, SIGN, **keys, s=stage, o=outcome, n=note)
