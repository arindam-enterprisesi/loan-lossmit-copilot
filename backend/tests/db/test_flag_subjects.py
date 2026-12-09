"""C5: a flag's subject as real foreign keys (migration 0024).

``entity_type`` and ``entity_id`` stay (the unique key and the code use them). A document or field
flag now also fills ``document_id`` or ``field_id``; an analysis check, whose ``entity_id`` is a
derived id that is no row, fills ``run_id`` from its evidence. A CHECK keeps them in agreement.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.services import flags as flag_service
from tests.db.conftest import alembic_config, expect_db_error


async def _field(conn: AsyncConnection, document_id: uuid.UUID) -> uuid.UUID:
    run = (
        await conn.execute(
            sa.text(
                "INSERT INTO extraction_runs (document_id, doc_type, active) "
                "VALUES (:d, 'pay_stub', true) RETURNING id"
            ),
            {"d": document_id},
        )
    ).scalar_one()
    result = await conn.execute(
        sa.text(
            "INSERT INTO fields (document_id, run_id, name, certainty) "
            "VALUES (:d, :r, 'net_pay', 'low') RETURNING id"
        ),
        {"d": document_id, "r": run},
    )
    return result.scalar_one()


async def _run(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'assets') RETURNING id"),
        {"c": case_id},
    )
    return result.scalar_one()


async def _raise(
    session: AsyncSession,
    case_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    evidence: dict[str, Any] | None = None,
) -> None:
    await flag_service.raise_flag(
        session,
        case_id=case_id,
        entity_type=entity_type,
        entity_id=entity_id,
        code="DI-CHK-02",
        severity="warning",
        message="m",
        evidence=evidence,
    )


async def _subject(session: AsyncSession) -> tuple[Any, ...]:
    row = (await session.execute(sa.text("SELECT document_id, field_id, run_id FROM flags"))).one()
    return tuple(row)


async def test_a_document_flag_fills_document_id(
    session: AsyncSession, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    await _raise(session, case_id, "document", document_id)
    assert await _subject(session) == (document_id, None, None)


async def test_a_field_flag_fills_field_id(
    session: AsyncSession, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    field = await _field(await session.connection(), document_id)
    await _raise(session, case_id, "field", field)
    assert await _subject(session) == (None, field, None)


async def test_an_analysis_check_fills_run_id_from_its_evidence(
    session: AsyncSession, case_id: uuid.UUID
) -> None:
    run = await _run(await session.connection(), case_id)
    await _raise(session, case_id, "asset_check", uuid.uuid4(), {"run_id": str(run)})
    assert await _subject(session) == (None, None, run)


async def test_a_check_whose_run_is_unknown_or_missing_has_no_subject_column(
    session: AsyncSession, case_id: uuid.UUID
) -> None:
    await _raise(session, case_id, "credit_check", uuid.uuid4(), {"run_id": str(uuid.uuid4())})
    await _raise(session, case_id, "budget_check", uuid.uuid4(), {"run_id": "not-a-uuid"})
    await _raise(session, case_id, "income_check", uuid.uuid4(), None)
    rows = (await session.execute(sa.text("SELECT document_id, field_id, run_id FROM flags"))).all()
    assert len(rows) == 3 and all(tuple(r) == (None, None, None) for r in rows)


async def test_a_filled_subject_must_agree_with_the_entity_type(
    conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    run = await _run(conn, case_id)
    insert = (
        "INSERT INTO flags (case_id, feature, entity_type, entity_id, code, severity, message, "
        "document_id, run_id) VALUES (:c, 'f', :t, :e, 'X', 'warning', 'm', :d, :r)"
    )
    base = {"c": case_id, "e": uuid.uuid4(), "d": None, "r": None}
    await conn.execute(sa.text(insert), {**base, "t": "document", "d": document_id})
    await conn.execute(sa.text(insert), {**base, "t": "asset_check", "r": run, "e": uuid.uuid4()})
    await expect_db_error(conn, insert, **{**base, "t": "field", "d": document_id})
    await expect_db_error(conn, insert, **{**base, "t": "document", "r": run})
    await expect_db_error(conn, insert, **{**base, "t": "asset_check", "d": document_id})


async def test_the_foreign_keys_are_real_and_a_deleted_document_takes_its_flags(
    conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    await expect_db_error(
        conn,
        "INSERT INTO flags (case_id, feature, entity_type, entity_id, code, severity, message, "
        "document_id) VALUES (:c, 'f', 'document', :d, 'X', 'warning', 'm', :d)",
        c=case_id,
        d=uuid.uuid4(),
    )
    await conn.execute(
        sa.text(
            "INSERT INTO flags (case_id, feature, entity_type, entity_id, code, severity, message, "
            "document_id) VALUES (:c, 'f', 'document', :d, 'X', 'warning', 'm', :d)"
        ),
        {"c": case_id, "d": document_id},
    )
    await conn.execute(sa.text("DELETE FROM documents WHERE id = :d"), {"d": document_id})
    left = (await conn.execute(sa.text("SELECT count(*) FROM flags"))).scalar_one()
    assert left == 0


# --- migration 0024 ------------------------------------------------------------------------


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


def test_migration_0024_backfills_the_subjects_that_still_exist(fresh_db_url: str) -> None:
    config = alembic_config(fresh_db_url)
    command.upgrade(config, "0023")
    user, case, document, run, ghost = (uuid.uuid4() for _ in range(5))
    flag_sql = (
        "INSERT INTO flags (case_id, feature, entity_type, entity_id, code, severity, message, "
        "evidence) VALUES (:c, 'f', :t, :e, :code, 'warning', 'm', CAST(:ev AS jsonb))"
    )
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
            "INSERT INTO documents (id, case_id, file_name, s3_key, sha256, mime, size_bytes) "
            "VALUES (:d, :c, 'a.pdf', 'k', :h, 'application/pdf', 1)",
            {"d": document, "c": case, "h": "a" * 64},
        ),
        (
            "INSERT INTO analysis_runs (id, case_id, feature) VALUES (:r, :c, 'assets')",
            {"r": run, "c": case},
        ),
        (flag_sql, {"c": case, "t": "document", "e": document, "code": "A", "ev": "null"}),
        (flag_sql, {"c": case, "t": "document", "e": ghost, "code": "B", "ev": "null"}),  # no row
        (
            flag_sql,
            {
                "c": case,
                "t": "asset_check",
                "e": uuid.uuid4(),
                "code": "C",
                "ev": json.dumps({"run_id": str(run)}),
            },
        ),
        (
            flag_sql,
            {
                "c": case,
                "t": "credit_check",
                "e": uuid.uuid4(),
                "code": "D",
                "ev": json.dumps({"run_id": "not-a-uuid"}),
            },
        ),
    ]
    asyncio.run(_exec(fresh_db_url, statements))

    command.upgrade(config, "0024")

    rows = asyncio.run(
        _exec(fresh_db_url, [("SELECT code, document_id, run_id FROM flags ORDER BY code", {})])
    )
    assert rows == [("A", document, None), ("B", None, None), ("C", None, run), ("D", None, None)]
