"""C3: a lender view's calculations as rows with real foreign keys (migration 0022).

``lender_views.calculation_ids`` (an array) is still what readers use. The junction table holds the
same ids in the same order; writers fill both, and migration 0022 backfilled existing views.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models import LenderView
from app.services import lender_views
from tests.db.conftest import alembic_config, expect_db_error


async def _run(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'lm_recommendation') "
            "RETURNING id"
        ),
        {"c": case_id},
    )
    return result.scalar_one()


async def _calc(conn: AsyncConnection, case_id: uuid.UUID, run: uuid.UUID, name: str) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO calculations (run_id, case_id, name, value, unit, formula, inputs, "
            "working) VALUES (:r, :c, :n, 1, 'usd', 'f', '{}'::jsonb, 'w') RETURNING id"
        ),
        {"r": run, "c": case_id, "n": name},
    )
    return result.scalar_one()


async def _view(conn: AsyncConnection, run: uuid.UUID, ids: list[uuid.UUID]) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO lender_views (run_id, foreclosure_loss, modification_cost, advantage, "
            "settings, calculation_ids) VALUES (:r, 16310.00, 13893.00, 2417.00, "
            "CAST('{}' AS jsonb), CAST(:ids AS uuid[])) RETURNING id"
        ),
        {"r": run, "ids": ids},
    )
    return result.scalar_one()


async def test_the_table_is_keyed_by_the_pair_and_orders_its_rows(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    first, second = await _calc(conn, case_id, run, "a"), await _calc(conn, case_id, run, "b")
    view = await _view(conn, run, [first, second])
    insert = (
        "INSERT INTO lender_view_calculations (lender_view_id, calculation_id, position) "
        "VALUES (:v, :c, :p)"
    )
    await conn.execute(sa.text(insert), {"v": view, "c": first, "p": 0})
    await expect_db_error(conn, insert, v=view, c=first, p=1)  # a figure is listed once
    await expect_db_error(conn, insert, v=view, c=second, p=0)  # and each place is taken once
    await expect_db_error(conn, insert, v=view, c=second, p=-1)
    await expect_db_error(conn, insert, v=view, c=uuid.uuid4(), p=1)  # a real calculation only
    await conn.execute(sa.text(insert), {"v": view, "c": second, "p": 1})


async def test_the_rows_go_when_their_view_or_calculation_goes(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    first, second = await _calc(conn, case_id, run, "a"), await _calc(conn, case_id, run, "b")
    view = await _view(conn, run, [first, second])
    for position, calc in enumerate((first, second)):
        await conn.execute(
            sa.text("INSERT INTO lender_view_calculations VALUES (:v, :c, :p, now())"),
            {"v": view, "c": calc, "p": position},
        )
    await conn.execute(sa.text("DELETE FROM calculations WHERE id = :c"), {"c": second})
    left = (
        await conn.execute(sa.text("SELECT count(*) FROM lender_view_calculations"))
    ).scalar_one()
    assert left == 1
    await conn.execute(sa.text("DELETE FROM lender_views WHERE id = :v"), {"v": view})
    left = (
        await conn.execute(sa.text("SELECT count(*) FROM lender_view_calculations"))
    ).scalar_one()
    assert left == 0


async def test_link_calculations_writes_the_arrays_ids_in_order_once(
    session: AsyncSession, case_id: uuid.UUID
) -> None:
    conn = await session.connection()
    run = await _run(conn, case_id)
    ids = [await _calc(conn, case_id, run, name) for name in ("x", "y", "z")]
    view = LenderView(
        run_id=run,
        foreclosure_loss=1,
        modification_cost=1,
        advantage=0,
        settings={},
        calculation_ids=[ids[2], ids[0], ids[1], ids[0]],  # a repeat is listed once
    )
    session.add(view)
    await lender_views.link_calculations(session, view)
    rows = await session.execute(
        sa.text(
            "SELECT calculation_id, position FROM lender_view_calculations "
            "WHERE lender_view_id = :v ORDER BY position"
        ),
        {"v": view.id},
    )
    assert [tuple(r) for r in rows] == [(ids[2], 0), (ids[0], 1), (ids[1], 2)]


# --- migration 0022 ------------------------------------------------------------------------


async def _exec(url: str, statements: list[tuple[str, dict[str, Any]]]) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            last: list[tuple[Any, ...]] = []
            for sql, params in statements:
                result = await connection.execute(sa.text(sql), params)
                last = [tuple(r) for r in result] if result.returns_rows else []
            return last
    finally:
        await engine.dispose()


def test_migration_0022_backfills_existing_views_in_array_order(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "0021")
    user, case, run, view = (uuid.uuid4() for _ in range(4))
    calc_a, calc_b, missing = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    setup: list[tuple[str, dict[str, Any]]] = [
        (
            "INSERT INTO users (id, username, name, role, password_hash) "
            "VALUES (:u, 'u', 'U', 'underwriter', 'h')",
            {"u": user},
        ),
        (
            "INSERT INTO cases (id, case_ref, pillar, title, created_by) "
            "VALUES (:c, 'LM-0001', 'loss_mitigation', 'T', :u)",
            {"c": case, "u": user},
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature) VALUES (:r, :c, 'lm_recommendation')",
            {"r": run, "c": case},
        ),
    ]
    for calc, name in ((calc_a, "a"), (calc_b, "b")):
        setup.append(
            (
                "INSERT INTO calculations (id, run_id, case_id, name, value, unit, formula, "
                "inputs, working) VALUES (:i, :r, :c, :n, 1, 'usd', 'f', '{}'::jsonb, 'w')",
                {"i": calc, "r": run, "c": case, "n": name},
            )
        )
    setup.append(
        (
            "INSERT INTO lender_views (id, run_id, foreclosure_loss, modification_cost, "
            "advantage, settings, calculation_ids) "
            "VALUES (:v, :r, 1, 1, 0, '{}'::jsonb, CAST(:ids AS uuid[]))",
            {"v": view, "r": run, "ids": [calc_b, missing, calc_a]},  # one id has no calculation
        )
    )
    asyncio.run(_exec(fresh_db_url, setup))

    command.upgrade(config, "0022")

    rows = asyncio.run(
        _exec(
            fresh_db_url,
            [
                (
                    "SELECT calculation_id, position FROM lender_view_calculations "
                    "WHERE lender_view_id = :v ORDER BY position",
                    {"v": view},
                )
            ],
        )
    )
    assert rows == [(calc_b, 0), (calc_a, 1)]  # array order kept, the dangling id skipped
