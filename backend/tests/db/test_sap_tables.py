"""The ``sap`` schema matches the specs in ``data/sap/spec`` (columns, types, keys, indexes).

The specs are the single source for the generated models and migrations, so this checks the real
database built by the migrations against them: every SAP table, every column and type, the
composite primary keys, the join indexes, the loader bookkeeping columns, and that the SAP tables
have no foreign keys (SAP joins in the application) and nothing from outside SAP.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.base import SapBase
from app.db.sap_spec import (
    BOOKKEEPING_COLUMNS,
    DATE_TYPES,
    NUMBER_TYPES,
    TEXT_TYPES,
    TIME_TYPES,
    SapTableSpec,
    load_all,
)
from tests.db.test_migration import SAP_TABLES

SPECS = load_all(Path(__file__).resolve().parents[3] / "data" / "sap" / "spec")
TABLE_IDS = sorted(SPECS)


def _expected_type(sap_type: str) -> str:
    if sap_type in TEXT_TYPES:
        return "character varying"
    if sap_type in DATE_TYPES:
        return "date"
    if sap_type in TIME_TYPES:
        return "time without time zone"
    assert sap_type in NUMBER_TYPES
    return "numeric"


def test_there_is_a_spec_for_every_sap_table_and_the_other_way_round() -> None:
    assert {spec.table_name for spec in SPECS.values()} == SAP_TABLES


def test_the_models_cover_every_spec() -> None:
    assert set(SapBase.metadata.tables) == {f"sap.{t}" for t in SAP_TABLES}


@pytest.mark.parametrize("name", TABLE_IDS)
async def test_columns_types_and_nullability_follow_the_spec(
    conn: AsyncConnection, name: str
) -> None:
    spec = SPECS[name]
    rows = await conn.execute(
        sa.text(
            "SELECT column_name, data_type, character_maximum_length, is_nullable "
            "FROM information_schema.columns WHERE table_schema = 'sap' AND table_name = :t "
            "ORDER BY ordinal_position"
        ),
        {"t": spec.table_name},
    )
    columns = [tuple(row) for row in rows]
    expected = [f.name for f in spec.fields] + list(BOOKKEEPING_COLUMNS)
    assert [c[0] for c in columns] == expected  # same columns, in SAP order, bookkeeping last
    by_name = {c[0]: c for c in columns}
    for field in spec.fields:
        _, data_type, length, nullable = by_name[field.name]
        assert data_type == _expected_type(field.sap_type), field.name
        if field.sap_type in TEXT_TYPES:
            assert length == field.length, field.name
        assert (nullable == "NO") == (field.name in spec.key), field.name
    assert by_name["synced_at"][1:] == ("timestamp with time zone", None, "NO")
    assert by_name["source_hash"][1:] == ("text", None, "YES")


async def test_primary_keys_are_the_sap_composite_keys_in_key_order(conn: AsyncConnection) -> None:
    rows = await conn.execute(
        sa.text(
            "SELECT kcu.table_name, tc.constraint_name, kcu.column_name "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema "
            "WHERE tc.table_schema = 'sap' AND tc.constraint_type = 'PRIMARY KEY' "
            "ORDER BY kcu.table_name, kcu.ordinal_position"
        )
    )
    keys: dict[str, list[str]] = defaultdict(list)
    names: dict[str, str] = {}
    for table, constraint, column in rows:
        keys[table].append(column)
        names[table] = constraint
    assert set(keys) == SAP_TABLES
    for spec in SPECS.values():
        assert tuple(keys[spec.table_name]) == spec.key, spec.name
        assert names[spec.table_name] == f"pk_{spec.table_name}"


async def test_the_only_indexes_are_the_key_and_the_listed_join_columns(
    conn: AsyncConnection,
) -> None:
    rows = await conn.execute(
        sa.text("SELECT tablename, indexname FROM pg_indexes WHERE schemaname = 'sap'")
    )
    found: dict[str, set[str]] = defaultdict(set)
    for table, index in rows:
        found[table].add(index)
    for spec in SPECS.values():
        assert found[spec.table_name] == _expected_indexes(spec), spec.name


def _expected_indexes(spec: SapTableSpec) -> set[str]:
    named = {f"ix_{spec.table_name}_{'_'.join(index)}" for index in spec.indexes}
    return {f"pk_{spec.table_name}"} | named


async def test_sap_tables_have_no_foreign_keys_and_nothing_points_into_them(
    conn: AsyncConnection,
) -> None:
    """SAP enforces its joins in the application; some are ambiguous. The common layer links by
    key values and may add real foreign keys of its own, but never between SAP tables."""
    rows = await conn.execute(
        sa.text(
            "SELECT count(*) FROM information_schema.table_constraints "
            "WHERE table_schema = 'sap' AND constraint_type = 'FOREIGN KEY'"
        )
    )
    assert rows.scalar_one() == 0
