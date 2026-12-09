"""The case communications' tables (migration 0036).

A case has one draft of each type. Versions are only added, and a person's review or release is
recorded against one version. All three tables take their case's tenant from the row's case and sit
behind the same tenant policy as the rest of the case.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.enums import DraftActionKind, DraftOrigin, DraftSectionKind, DraftType
from tests.db.conftest import expect_db_error
from tests.db.test_row_level_security import _as_ordinary_role, _as_tenant, _case, _tenant

NEW_TABLES = ("drafts", "draft_versions", "draft_actions")
FINGERPRINT = "a" * 64

RUN = "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'lm_communication') RETURNING id"
DRAFT = (
    "INSERT INTO drafts (case_id, type, run_id, created_by) VALUES (:c, :t, :r, :u) RETURNING id"
)
VERSION = (
    "INSERT INTO draft_versions (case_id, draft_id, version, origin, template_id, "
    "template_version, settings_version, sections, facts, input_fingerprint) "
    "VALUES (:c, :d, :v, :o, 'lm-case-summary', '1', '1', '[]'::jsonb, '[]'::jsonb, :f) "
    "RETURNING id"
)
ACTION = (
    'INSERT INTO draft_actions (case_id, draft_version_id, kind, "by") '
    "VALUES (:c, :v, :k, :u) RETURNING id"
)


async def _draft(
    conn: AsyncConnection, case: uuid.UUID, user: uuid.UUID, kind: str = "case_summary"
) -> uuid.UUID:
    run = (await conn.execute(sa.text(RUN), {"c": case})).scalar_one()
    values = {"c": case, "t": kind, "r": run, "u": user}
    return (await conn.execute(sa.text(DRAFT), values)).scalar_one()


async def _version(conn: AsyncConnection, case: uuid.UUID, draft: uuid.UUID) -> uuid.UUID:
    values = {"c": case, "d": draft, "v": 1, "o": "generated", "f": FINGERPRINT}
    return (await conn.execute(sa.text(VERSION), values)).scalar_one()


def test_the_closed_sets_of_a_draft() -> None:
    assert [t.value for t in DraftType] == [
        "case_summary",
        "missing_document_request",
        "borrower_status_update",
    ]
    assert [k.value for k in DraftSectionKind] == ["fixed", "list", "facts", "free"]
    assert [o.value for o in DraftOrigin] == ["generated", "edited", "regenerated"]
    assert [a.value for a in DraftActionKind] == ["reviewed", "released"]


async def test_a_case_has_one_draft_of_each_type(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    await _draft(conn, case_id, user_id)
    await _draft(conn, case_id, user_id, "borrower_status_update")
    run = (await conn.execute(sa.text(RUN), {"c": case_id})).scalar_one()
    values = {"c": case_id, "r": run, "u": user_id}

    await expect_db_error(conn, DRAFT, t="case_summary", **values)
    await expect_db_error(conn, DRAFT, t="decision_letter", **values)


async def test_versions_count_from_one_and_never_repeat(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    draft = await _draft(conn, case_id, user_id)
    await _version(conn, case_id, draft)
    good = {"c": case_id, "d": draft, "v": 2, "o": "edited", "f": FINGERPRINT}

    for change in ({"v": 1}, {"v": 0}, {"o": "sent"}, {"f": None}):
        await expect_db_error(conn, VERSION, **{**good, **change})
    await conn.execute(sa.text(VERSION), good)

    assert await conn.scalar(sa.text("SELECT count(*) FROM draft_versions")) == 2


async def test_an_action_is_a_review_or_a_release_by_a_person(
    conn: AsyncConnection, case_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    version = await _version(conn, case_id, await _draft(conn, case_id, user_id))
    good = {"c": case_id, "v": version, "k": "reviewed", "u": user_id}
    await conn.execute(sa.text(ACTION), good)

    for change in ({"k": "sent"}, {"k": "approved"}, {"u": None}):
        await expect_db_error(conn, ACTION, **{**good, **change})
    assert await conn.scalar(sa.text("SELECT at IS NOT NULL FROM draft_actions")) is True


async def test_the_rows_go_with_their_case_and_are_hidden_from_other_tenants(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    mine, theirs = await _tenant(conn, "mine"), await _tenant(conn, "theirs")
    case = await _case(conn, user_id, "LM-0902", mine)
    version = await _version(conn, case, await _draft(conn, case, user_id))
    await conn.execute(sa.text(ACTION), {"c": case, "v": version, "k": "reviewed", "u": user_id})
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT tenant_id FROM {table}")) == mine, table

    await _as_ordinary_role(conn)
    await _as_tenant(conn, theirs)
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0, table
    await _as_tenant(conn, mine)
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 1, table

    await conn.execute(sa.text("RESET ROLE"))
    await conn.execute(sa.text("DELETE FROM cases WHERE id = :c"), {"c": case})
    for table in NEW_TABLES:
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0, table
