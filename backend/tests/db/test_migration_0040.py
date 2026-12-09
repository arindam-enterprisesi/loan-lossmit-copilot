"""0040 renames the role lm_specialist to loss_mitigation, and can be undone.

Builds a database at revision 0039, puts users in it with the OLD role value, then runs the
migration both ways.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.db.conftest import alembic_config

LM_USER = uuid.UUID("11111111-0000-4000-8000-000000000001")
UW_USER = uuid.UUID("11111111-0000-4000-8000-000000000002")


async def _run(url: str, sql: str, **params: Any) -> list[list[Any]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(sa.text(sql), params)
            return [list(row) for row in result] if result.returns_rows else []
    finally:
        await engine.dispose()


def execute(url: str, sql: str, **params: Any) -> list[list[Any]]:
    return asyncio.run(_run(url, sql, **params))


def roles(url: str) -> dict[str, str]:
    return {name: role for name, role in execute(url, "SELECT username, role FROM users")}


def check_definitions(url: str) -> dict[str, str]:
    rows = execute(
        url,
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname IN ('ck_users_role', 'ck_sign_offs_role_is_a_role')",
    )
    return {name: definition for name, definition in rows}


def add_user(url: str, user_id: uuid.UUID, username: str, role: str) -> None:
    execute(
        url,
        "INSERT INTO users (id, username, name, role, password_hash) VALUES (:i, :u, :u, :r, 'h')",
        i=user_id,
        u=username,
        r=role,
    )


@pytest.fixture
def at_0039(fresh_db_url: str) -> str:
    command.upgrade(alembic_config(fresh_db_url), "0039")
    add_user(fresh_db_url, LM_USER, "lm_specialist", "lm_specialist")
    add_user(fresh_db_url, UW_USER, "underwriter", "underwriter")
    return fresh_db_url


def test_upgrade_renames_the_role_and_leaves_the_others(at_0039: str) -> None:
    command.upgrade(alembic_config(at_0039), "0040")

    assert roles(at_0039) == {"lm_specialist": "loss_mitigation", "underwriter": "underwriter"}


def test_upgrade_swaps_both_check_constraints(at_0039: str) -> None:
    command.upgrade(alembic_config(at_0039), "0040")

    for definition in check_definitions(at_0039).values():
        assert "loss_mitigation" in definition
        assert "lm_specialist" not in definition


def test_after_upgrade_the_old_value_is_refused_and_the_new_one_accepted(at_0039: str) -> None:
    command.upgrade(alembic_config(at_0039), "0040")

    add_user(at_0039, uuid.uuid4(), "second", "loss_mitigation")
    with pytest.raises(DBAPIError):
        add_user(at_0039, uuid.uuid4(), "third", "lm_specialist")


def test_downgrade_restores_the_old_role_value(at_0039: str) -> None:
    command.upgrade(alembic_config(at_0039), "0040")
    command.downgrade(alembic_config(at_0039), "0039")

    assert roles(at_0039) == {"lm_specialist": "lm_specialist", "underwriter": "underwriter"}
    for definition in check_definitions(at_0039).values():
        assert "lm_specialist" in definition
        assert "loss_mitigation" not in definition
    with pytest.raises(DBAPIError):
        add_user(at_0039, uuid.uuid4(), "fourth", "loss_mitigation")
