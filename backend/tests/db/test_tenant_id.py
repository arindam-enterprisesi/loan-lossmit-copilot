"""C10: tenant_id on every case-scoped table, filled from the case (migration 0030).

Row-Level Security can then be written against the row itself. A trigger fills the value on insert,
so no service sets it; a test finds the tables with a ``case_id`` so a new one cannot miss it.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from tests.db.conftest import alembic_config, expect_db_error, insert_case, insert_document

# Has a case_id but no tenant_id on purpose: append-only, its tenant follows from its case.
EXEMPT = {"audit_events"}


async def _tenant(conn: AsyncConnection, name: str = "Sample Lender") -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"), {"n": name}
    )
    return result.scalar_one()


async def _case_with_tenant(
    conn: AsyncConnection, user_id: uuid.UUID, tenant: uuid.UUID
) -> uuid.UUID:
    case = await insert_case(conn, user_id)
    await conn.execute(
        sa.text("UPDATE cases SET tenant_id = :t WHERE id = :c"), {"t": tenant, "c": case}
    )
    return case


async def test_every_table_with_a_case_id_has_a_tenant_id(conn: AsyncConnection) -> None:
    rows = await conn.execute(
        sa.text(
            "SELECT table_name, bool_or(column_name = 'tenant_id') AS has_tenant "
            "FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name IN (SELECT table_name FROM information_schema.columns "
            "  WHERE table_schema = 'public' AND column_name = 'case_id') "
            "GROUP BY table_name"
        )
    )
    missing = {r.table_name for r in rows if not r.has_tenant} - EXEMPT
    assert missing == set(), f"add tenant_id (and the trigger) to: {sorted(missing)}"


async def test_a_new_row_gets_its_cases_tenant(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    tenant = await _tenant(conn)
    case = await _case_with_tenant(conn, user_id, tenant)
    document = await insert_document(conn, case)
    run = (
        await conn.execute(
            sa.text(
                "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'income') RETURNING id"
            ),
            {"c": case},
        )
    ).scalar_one()
    for table, row in (("documents", document), ("analysis_runs", run)):
        got = (
            await conn.execute(sa.text(f"SELECT tenant_id FROM {table} WHERE id = :i"), {"i": row})
        ).scalar_one()
        assert got == tenant, table


async def test_a_case_without_a_tenant_leaves_its_rows_without_one(
    conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    got = (
        await conn.execute(
            sa.text("SELECT tenant_id FROM documents WHERE id = :i"), {"i": document_id}
        )
    ).scalar_one()
    assert got is None


async def test_an_explicit_tenant_is_kept_and_must_exist(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    tenant, other = await _tenant(conn, "A"), await _tenant(conn, "B")
    case = await _case_with_tenant(conn, user_id, tenant)
    insert = (
        "INSERT INTO documents (case_id, file_name, s3_key, sha256, mime, size_bytes, tenant_id) "
        "VALUES (:c, 'a.pdf', :k, :h, 'application/pdf', 1, :t)"
    )
    params = {"c": case, "k": f"k/{uuid.uuid4().hex}", "h": "a" * 64}
    await conn.execute(sa.text(insert), {**params, "t": other})  # an explicit value wins
    got = (await conn.execute(sa.text("SELECT tenant_id FROM documents"))).scalar_one()
    assert got == other
    await expect_db_error(conn, insert, **{**params, "k": "k/other", "t": uuid.uuid4()})


async def test_a_tenant_with_cases_cannot_be_deleted(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    tenant = await _tenant(conn)
    await _case_with_tenant(conn, user_id, tenant)
    await expect_db_error(conn, "DELETE FROM tenants WHERE id = :t", t=tenant)
    await expect_db_error(  # and a case needs a real tenant
        conn, "UPDATE cases SET tenant_id = :t", t=uuid.uuid4()
    )


# --- migration 0030 ------------------------------------------------------------------------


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


def test_migration_0030_backfills_existing_rows_from_their_case(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "0029")
    user, tenant, with_t, without_t, run_a, run_b = (uuid.uuid4() for _ in range(6))
    statements: list[tuple[str, dict[str, Any]]] = [
        (
            "INSERT INTO users (id, username, name, role, password_hash) "
            "VALUES (:u, 'u', 'U', 'underwriter', 'h')",
            {"u": user},
        ),
        ("INSERT INTO tenants (id, name) VALUES (:t, 'Lender')", {"t": tenant}),
        (
            "INSERT INTO cases (id, case_ref, pillar, title, created_by, tenant_id) "
            "VALUES (:c, 'LP-0001', 'underwriting', 'T', :u, :t)",
            {"c": with_t, "u": user, "t": tenant},
        ),
        (
            "INSERT INTO cases (id, case_ref, pillar, title, created_by) "
            "VALUES (:c, 'LP-0002', 'underwriting', 'T', :u)",
            {"c": without_t, "u": user},
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature) VALUES (:r, :c, 'income')",
            {"r": run_a, "c": with_t},
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature) VALUES (:r, :c, 'income')",
            {"r": run_b, "c": without_t},
        ),
    ]
    asyncio.run(_exec(fresh_db_url, statements))

    command.upgrade(config, "0030")

    rows = asyncio.run(
        _exec(fresh_db_url, [("SELECT id, tenant_id FROM analysis_runs ORDER BY id", {})])
    )
    assert dict(rows) == {run_a: tenant, run_b: None}
