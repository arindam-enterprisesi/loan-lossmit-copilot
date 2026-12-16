"""C4: which settings versions a run used, with real foreign keys (migration 0023).

``analysis_runs.config_versions`` (kind -> name, version, label, hash) is still what the API
returns. A trigger keeps ``analysis_run_config_versions`` in step with it, so a run points at the
exact ``config_versions`` rows it used, and a version a run used can never be deleted.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from tests.db.conftest import alembic_config, expect_db_error

HASH_A = "a" * 64
HASH_B = "b" * 64


async def _version(
    conn: AsyncConnection, kind: str, name: str, version: str, digest: str
) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO config_versions (kind, name, version, label, source, content_hash) "
            "VALUES (:k, :n, :v, 'illustrative', 'test', :h) RETURNING id"
        ),
        {"k": kind, "n": name, "v": version, "h": digest},
    )
    return result.scalar_one()


def _entry(name: str, version: str, digest: str | None) -> dict[str, str]:
    entry = {"name": name, "version": version, "label": "illustrative"}
    return entry | ({"hash": digest} if digest else {})


async def _run(conn: AsyncConnection, case_id: uuid.UUID, versions: dict[str, Any]) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO analysis_runs (case_id, feature, config_versions) "
            "VALUES (:c, 'income', CAST(:v AS jsonb)) RETURNING id"
        ),
        {"c": case_id, "v": json.dumps(versions)},
    )
    return result.scalar_one()


async def _linked(conn: AsyncConnection, run: uuid.UUID) -> list[tuple[Any, ...]]:
    rows = await conn.execute(
        sa.text(
            "SELECT kind, config_version_id FROM analysis_run_config_versions "
            "WHERE run_id = :r ORDER BY kind"
        ),
        {"r": run},
    )
    return [tuple(r) for r in rows]


async def test_a_run_is_linked_to_the_exact_versions_it_used(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    income = await _version(conn, "income_method", "income_method", "2026-11-24", HASH_A)
    thresholds = await _version(conn, "thresholds", "thresholds", "2026-11-24.2", HASH_B)
    run = await _run(
        conn,
        case_id,
        {
            "income_method": _entry("income_method", "2026-11-24", HASH_A),
            "thresholds": _entry("thresholds", "2026-11-24.2", HASH_B),
        },
    )
    assert await _linked(conn, run) == [("income_method", income), ("thresholds", thresholds)]


async def test_an_entry_with_no_matching_version_row_is_not_listed(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    await _version(conn, "income_method", "income_method", "v1", HASH_A)
    run = await _run(
        conn,
        case_id,
        {
            "income_method": _entry("income_method", "v1", HASH_B),  # same file, other content
            "agents": {"version": "1", "label": "illustrative"},  # no hash: not a recorded file
        },
    )
    assert await _linked(conn, run) == []


async def test_changing_the_runs_versions_replaces_the_links(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    first = await _version(conn, "income_method", "income_method", "v1", HASH_A)
    second = await _version(conn, "income_method", "income_method", "v2", HASH_B)
    run = await _run(conn, case_id, {"income_method": _entry("income_method", "v1", HASH_A)})
    assert await _linked(conn, run) == [("income_method", first)]
    await conn.execute(
        sa.text("UPDATE analysis_runs SET config_versions = CAST(:v AS jsonb) WHERE id = :r"),
        {"v": json.dumps({"income_method": _entry("income_method", "v2", HASH_B)}), "r": run},
    )
    assert await _linked(conn, run) == [("income_method", second)]


async def test_a_version_a_run_used_cannot_be_deleted_and_a_run_takes_its_links_with_it(
    conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    version = await _version(conn, "income_method", "income_method", "v1", HASH_A)
    run = await _run(conn, case_id, {"income_method": _entry("income_method", "v1", HASH_A)})
    await expect_db_error(conn, "DELETE FROM config_versions WHERE id = :v", v=version)
    await conn.execute(sa.text("DELETE FROM analysis_runs WHERE id = :r"), {"r": run})
    assert await _linked(conn, run) == []
    await conn.execute(sa.text("DELETE FROM config_versions WHERE id = :v"), {"v": version})


async def test_a_run_uses_one_version_per_kind(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    first = await _version(conn, "income_method", "income_method", "v1", HASH_A)
    second = await _version(conn, "income_method", "income_method", "v2", HASH_B)
    run = await _run(conn, case_id, {"income_method": _entry("income_method", "v1", HASH_A)})
    await expect_db_error(
        conn,
        "INSERT INTO analysis_run_config_versions (run_id, config_version_id, kind) "
        "VALUES (:r, :v, 'income_method')",
        r=run,
        v=second,
    )
    assert await _linked(conn, run) == [("income_method", first)]


# --- migration 0023 ------------------------------------------------------------------------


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


def test_migration_0023_backfills_existing_runs(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "0022")
    user, case, version, run, other = (uuid.uuid4() for _ in range(5))
    statements: list[tuple[str, dict[str, Any]]] = [
        (
            "INSERT INTO users (id, username, name, role, password_hash) "
            "VALUES (:u, 'u', 'U', 'underwriter', 'h')",
            {"u": user},
        ),
        (
            "INSERT INTO cases (id, case_ref, pillar, title, created_by) "
            "VALUES (:c, 'LP-0001', 'underwriting', 'T', :u)",
            {"c": case, "u": user},
        ),
        (
            "INSERT INTO config_versions (id, kind, name, version, label, source, content_hash) "
            "VALUES (:v, 'income_method', 'income_method', 'v1', 'illustrative', 's', :h)",
            {"v": version, "h": HASH_A},
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature, config_versions) "
            "VALUES (:r, :c, 'income', CAST(:j AS jsonb))",
            {
                "r": run,
                "c": case,
                "j": json.dumps({"income_method": _entry("income_method", "v1", HASH_A)}),
            },
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature) VALUES (:r, :c, 'assets')",
            {"r": other, "c": case},  # no versions recorded
        ),
    ]
    asyncio.run(_exec(fresh_db_url, statements))

    command.upgrade(config, "0023")

    rows = asyncio.run(
        _exec(
            fresh_db_url,
            [("SELECT run_id, kind, config_version_id FROM analysis_run_config_versions", {})],
        )
    )
    assert rows == [(run, "income_method", version)]
