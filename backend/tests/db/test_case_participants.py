"""C1: a case's parties follow its ``borrower_names`` profile, and old cases are backfilled.

``cases.borrower_names`` is still what the API and the services read and return, in the same
order as before. Saving a profile also writes the same people as ``parties`` and
``case_participants`` (first name primary, the rest co-borrowers), so SAP and the copilot can
refer to the same people. Migration 0020 does the same for cases that already have names.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.enums import Role
from app.db.seed import seed
from tests.db.conftest import alembic_config
from tests.db.test_cases_api import DANIEL, PASSWORD, auth


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, PASSWORD)


def _profile(*names: str) -> dict[str, Any]:
    return {
        "borrower_names": list(names),
        "employment_type": "wage_earner",
        "reference_date": "2026-10-12",
    }


async def _put(client: httpx.AsyncClient, *names: str) -> None:
    response = await client.put(
        f"/api/v1/cases/{DANIEL}/profile", json=_profile(*names), headers=auth(Role.UNDERWRITER)
    )
    assert response.status_code == 200, response.text


async def _participants(session: AsyncSession, case: uuid.UUID = DANIEL) -> list[tuple[Any, ...]]:
    rows = await session.execute(
        sa.text(
            "SELECT p.full_name, cp.participant_role, cp.is_primary, cp.position, p.party_type "
            "FROM case_participants cp JOIN parties p ON p.id = cp.party_id "
            "WHERE cp.case_id = :c ORDER BY cp.position"
        ),
        {"c": case},
    )
    return [tuple(r) for r in rows]


async def _party_count(session: AsyncSession) -> int:
    return (await session.execute(sa.text("SELECT count(*) FROM parties"))).scalar_one()


async def test_saving_a_profile_writes_the_same_people_as_parties(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await _put(client, "Daniel Reyes", "Maria Reyes")
    assert await _participants(session) == [
        ("Daniel Reyes", "borrower", True, 0, "individual"),
        ("Maria Reyes", "co_borrower", False, 1, "individual"),
    ]
    # The API still returns the names exactly as entered, in order.
    got = await client.get(f"/api/v1/cases/{DANIEL}", headers=auth(Role.UNDERWRITER))
    assert got.json()["profile"]["borrower_names"] == ["Daniel Reyes", "Maria Reyes"]


async def test_editing_the_names_reuses_parties_and_removes_the_ones_left_over(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await _put(client, "Daniel Reyes", "Maria Reyes")
    maria = (
        await session.execute(sa.text("SELECT id FROM parties WHERE full_name = 'Maria Reyes'"))
    ).scalar_one()
    await _put(client, "Maria Reyes", "Luis Reyes")  # Daniel leaves, Luis joins, Maria moves up
    assert await _participants(session) == [
        ("Maria Reyes", "borrower", True, 0, "individual"),
        ("Luis Reyes", "co_borrower", False, 1, "individual"),
    ]
    still_maria = (
        await session.execute(sa.text("SELECT id FROM parties WHERE full_name = 'Maria Reyes'"))
    ).scalar_one()
    assert still_maria == maria  # the same party, not a copy
    names = (await session.execute(sa.text("SELECT full_name FROM parties"))).scalars().all()
    assert "Daniel Reyes" not in names  # nothing else pointed at him, so he is gone


async def test_a_repeated_name_is_one_participant_and_saving_again_changes_nothing(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await _put(client, "Daniel Reyes", "Daniel Reyes", "Maria Reyes")
    once = await _participants(session)
    assert [r[0] for r in once] == ["Daniel Reyes", "Maria Reyes"]
    parties = await _party_count(session)
    await _put(client, "Daniel Reyes", "Daniel Reyes", "Maria Reyes")
    assert await _participants(session) == once
    assert await _party_count(session) == parties


async def test_a_party_that_sap_knows_is_kept_when_its_name_leaves_the_case(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await _put(client, "Daniel Reyes", "Maria Reyes")
    maria = (
        await session.execute(sa.text("SELECT id FROM parties WHERE full_name = 'Maria Reyes'"))
    ).scalar_one()
    await session.execute(
        sa.text(
            "INSERT INTO party_identifiers (party_id, source_system, identifier_type, scope, "
            "identifier_value) VALUES (:p, 'sap-demo', 'sap_partner', '100', '1000000124')"
        ),
        {"p": maria},
    )
    await _put(client, "Daniel Reyes")
    assert [r[0] for r in await _participants(session)] == ["Daniel Reyes"]
    kept = await session.execute(
        sa.text("SELECT count(*) FROM parties WHERE id = :p"), {"p": maria}
    )
    assert kept.scalar_one() == 1


async def test_two_cases_with_the_same_name_do_not_share_a_party(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    """The same name on two cases is not proof of one person, so each case has its own party."""
    await _put(client, "Alex Smith")
    other = await client.put(
        f"/api/v1/cases/{_angela()}/profile",
        json=_profile("Alex Smith"),
        headers=auth(Role.LOSS_MITIGATION),
    )
    assert other.status_code == 200, other.text
    ids = (
        (await session.execute(sa.text("SELECT DISTINCT party_id FROM case_participants")))
        .scalars()
        .all()
    )
    assert len(ids) == 2


def _angela() -> uuid.UUID:
    from tests.db.test_cases_api import ANGELA

    return ANGELA


# --- migration 0020: cases that already have names ---------------------------------------------


async def _run(url: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(sa.text(sql), params)
            return [tuple(r) for r in result] if result.returns_rows else []
    finally:
        await engine.dispose()


def test_migration_0020_backfills_existing_cases_in_order_without_merging_them(
    fresh_db_url: str,
) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "0019")
    user = uuid.uuid4()
    first, second, third, none = (uuid.uuid4() for _ in range(4))
    asyncio.run(
        _run(
            fresh_db_url,
            "INSERT INTO users (id, username, name, role, password_hash) "
            "VALUES (:u, 'u', 'U', 'underwriter', 'h')",
            u=user,
        )
    )
    cases = (
        (first, "LP-0001", '["Daniel Reyes", "Maria Reyes", "Daniel Reyes", "  "]'),
        (second, "LP-0002", '["Daniel Reyes"]'),  # same name on another case: its own party
        (third, "LP-0003", "[]"),
    )
    for case, ref, names in cases:
        asyncio.run(
            _run(
                fresh_db_url,
                "INSERT INTO cases (id, case_ref, pillar, title, created_by, borrower_names) "
                "VALUES (:c, :r, 'underwriting', 'T', :u, CAST(:n AS jsonb))",
                c=case,
                r=ref,
                u=user,
                n=names,
            )
        )
    asyncio.run(
        _run(
            fresh_db_url,
            "INSERT INTO cases (id, case_ref, pillar, title, created_by) "
            "VALUES (:c, 'LP-0004', 'underwriting', 'T', :u)",
            c=none,
            u=user,
        )
    )

    command.upgrade(config, "0020")

    rows = asyncio.run(
        _run(
            fresh_db_url,
            "SELECT cp.case_id, p.full_name, cp.participant_role, cp.is_primary, cp.position, "
            "p.created_by FROM case_participants cp JOIN parties p ON p.id = cp.party_id "
            "ORDER BY cp.case_id, cp.position",
        )
    )
    by_case: dict[uuid.UUID, list[tuple[Any, ...]]] = {}
    for row in rows:
        by_case.setdefault(row[0], []).append(row[1:])
    assert by_case[first] == [
        ("Daniel Reyes", "borrower", True, 0, user),  # repeats and blanks dropped, order kept
        ("Maria Reyes", "co_borrower", False, 1, user),
    ]
    assert by_case[second] == [("Daniel Reyes", "borrower", True, 0, user)]
    assert third not in by_case and none not in by_case  # no names, no participants
    parties = asyncio.run(_run(fresh_db_url, "SELECT count(*) FROM parties"))
    assert parties == [(3,)]  # Daniel (case 1), Maria, Daniel (case 2): never merged
    # The old column is untouched.
    names = asyncio.run(
        _run(fresh_db_url, "SELECT borrower_names FROM cases WHERE id = :c", c=first)
    )
    assert names[0][0] == ["Daniel Reyes", "Maria Reyes", "Daniel Reyes", "  "]
