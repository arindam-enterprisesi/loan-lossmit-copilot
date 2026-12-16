"""Row-Level Security by tenant (D3, migration 0032), against the real schema.

The test database's role is a superuser, which bypasses RLS by Postgres's own rule, so the policy
tests ``SET LOCAL ROLE`` to an ordinary role created inside the test's transaction (it is rolled
back with it). Covered: every tenant table has the policy; a tenant sees its own rows and
unassigned ones, never another tenant's; with no tenant set nothing is filtered; a tenant cannot
write another's rows; the tenant is set per transaction and never leaks to the next user of a
pooled connection; it travels in the login token; and the API reports honestly whether isolation
is in force.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from app.db.enums import Role
from app.db.seed import seed
from app.db.session import _request_tenant
from app.db.tenant import log_rls_status, rls_status, set_session_tenant
from app.services.security import CurrentUser, create_access_token, decode_access_token
from tests.db.conftest import expect_db_error, insert_case, insert_document
from tests.db.test_cases_api import PASSWORD

NEW_CASE = (
    "INSERT INTO cases (case_ref, pillar, title, created_by, tenant_id) "
    "VALUES (:r, 'underwriting', 'T', :u, :t)"
)


async def _tenant(conn: AsyncConnection, name: str) -> uuid.UUID:
    result = await conn.execute(
        sa.text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"), {"n": name}
    )
    return result.scalar_one()


async def _case(
    conn: AsyncConnection, user: uuid.UUID, ref: str, tenant: uuid.UUID | None
) -> uuid.UUID:
    case = await insert_case(conn, user, case_ref=ref)
    await conn.execute(
        sa.text("UPDATE cases SET tenant_id = :t WHERE id = :c"), {"t": tenant, "c": case}
    )
    return case


async def _as_ordinary_role(conn: AsyncConnection) -> None:
    """Switch to a role RLS applies to (made here; gone when the test's transaction ends)."""
    await conn.execute(sa.text("CREATE ROLE rls_probe NOLOGIN"))
    await conn.execute(sa.text("GRANT ALL ON ALL TABLES IN SCHEMA public TO rls_probe"))
    await conn.execute(sa.text("SET LOCAL ROLE rls_probe"))


async def _as_tenant(conn: AsyncConnection, tenant: uuid.UUID | str | None) -> None:
    await conn.execute(
        sa.text("SELECT set_config('app.tenant_id', :t, true)"),
        {"t": "" if tenant is None else str(tenant)},
    )


async def _refs(conn: AsyncConnection) -> set[str]:
    return {r[0] for r in await conn.execute(sa.text("SELECT case_ref FROM cases"))}


# --- the policy itself ------------------------------------------------------------------------


async def test_every_table_with_a_tenant_id_has_the_forced_policy(conn: AsyncConnection) -> None:
    rows = await conn.execute(
        sa.text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
            "  (SELECT count(*) FROM pg_policies p "
            "   WHERE p.schemaname = 'public' AND p.tablename = c.relname "
            "   AND p.policyname = 'tenant_isolation') AS policies "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND EXISTS ("
            "  SELECT 1 FROM information_schema.columns k WHERE k.table_schema = 'public' "
            "  AND k.table_name = c.relname AND k.column_name = 'tenant_id') "
            "AND c.relname <> 'users'"
        )
    )
    found = {r.relname: (r.relrowsecurity, r.relforcerowsecurity, r.policies) for r in rows}
    # cases, parties, loans, the 19 case-scoped tables of 0030, the four agent tables of 0033,
    # the two pipeline tables of 0035, the three draft tables of 0036 and the case events of 0037
    # and the two compliance clock tables of 0038, the twelve of 0042, the file notes of 0043 and
    # the seven policy lab tables of 0045
    assert len(found) == 54
    assert all(value == (True, True, 1) for value in found.values()), found


async def test_a_tenant_sees_its_own_rows_and_unassigned_ones_but_never_another_tenants(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a, b = await _tenant(conn, "A"), await _tenant(conn, "B")
    await _case(conn, user_id, "LP-9001", a)
    await _case(conn, user_id, "LP-9002", b)
    await _case(conn, user_id, "LP-9003", None)
    await _as_ordinary_role(conn)

    await _as_tenant(conn, None)  # no tenant set (a job, the seed, a user with no tenant)
    assert await _refs(conn) == {"LP-9001", "LP-9002", "LP-9003"}
    await _as_tenant(conn, a)
    assert await _refs(conn) == {"LP-9001", "LP-9003"}  # not B's
    await _as_tenant(conn, b)
    assert await _refs(conn) == {"LP-9002", "LP-9003"}
    await _as_tenant(conn, "")  # an empty setting means "not set", like no tenant
    assert await _refs(conn) == {"LP-9001", "LP-9002", "LP-9003"}


async def test_a_superuser_bypasses_the_policy_which_is_why_the_api_reports_the_role(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a = await _tenant(conn, "A")
    await _case(conn, user_id, "LP-9001", a)
    await _case(conn, user_id, "LP-9002", None)
    await _as_tenant(conn, uuid.uuid4())  # a tenant with no rows at all
    assert await _refs(conn) == {"LP-9001", "LP-9002"}  # the test role is a superuser: no filtering


async def test_a_tenant_cannot_write_a_row_for_another_tenant_or_move_one(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a, b = await _tenant(conn, "A"), await _tenant(conn, "B")
    other = await _case(conn, user_id, "LP-9002", b)
    await _as_ordinary_role(conn)
    await _as_tenant(conn, a)

    await conn.execute(sa.text(NEW_CASE), {"r": "LP-9101", "u": user_id, "t": a})  # its own
    await conn.execute(sa.text(NEW_CASE), {"r": "LP-9102", "u": user_id, "t": None})  # unassigned
    await expect_db_error(conn, NEW_CASE, r="LP-9103", u=user_id, t=b)  # another tenant's
    await expect_db_error(  # moving its own row to another tenant
        conn, "UPDATE cases SET tenant_id = :t WHERE case_ref = 'LP-9101'", t=b
    )
    hidden = await conn.execute(  # another tenant's row cannot even be seen, so none is changed
        sa.text("UPDATE cases SET title = 'changed' WHERE id = :c"), {"c": other}
    )
    assert hidden.rowcount == 0
    deleted = await conn.execute(sa.text("DELETE FROM cases WHERE id = :c"), {"c": other})
    assert deleted.rowcount == 0


async def test_the_children_of_a_case_follow_it_and_new_rows_inherit_its_tenant(
    conn: AsyncConnection, user_id: uuid.UUID
) -> None:
    a, b = await _tenant(conn, "A"), await _tenant(conn, "B")
    case_a = await _case(conn, user_id, "LP-9001", a)
    case_b = await _case(conn, user_id, "LP-9002", b)
    await insert_document(conn, case_b)
    await _as_ordinary_role(conn)
    await _as_tenant(conn, a)
    assert await conn.scalar(sa.text("SELECT count(*) FROM documents")) == 0  # B's is hidden
    created = await insert_document(conn, case_a)  # the trigger fills the case's tenant
    assert (
        await conn.scalar(sa.text("SELECT tenant_id FROM documents WHERE id = :d"), {"d": created})
        == a
    )


# --- how the tenant reaches the database ------------------------------------------------------


@pytest.fixture
async def engine(migrated_db_url: str) -> AsyncIterator[Any]:
    eng = create_async_engine(migrated_db_url, poolclass=AsyncAdaptedQueuePool, pool_size=1)
    yield eng
    await eng.dispose()


async def _setting(session: AsyncSession) -> str | None:
    return (
        await session.execute(sa.text("SELECT current_setting('app.tenant_id', true)"))
    ).scalar_one()


async def test_the_tenant_is_set_in_every_transaction_of_a_scoped_session(engine: Any) -> None:
    tenant = str(uuid.uuid4())
    async with AsyncSession(engine, expire_on_commit=False) as session:
        set_session_tenant(session, tenant)
        assert await _setting(session) == tenant
        await session.commit()
        assert await _setting(session) == tenant  # the next transaction, set again
        await session.rollback()
        assert await _setting(session) == tenant


async def test_one_requests_tenant_never_reaches_the_next_user_of_the_connection(
    engine: Any,
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as scoped:
        set_session_tenant(scoped, str(uuid.uuid4()))
        await _setting(scoped)
        await scoped.commit()  # the connection goes back to the pool (it holds only one)
    async with AsyncSession(engine, expire_on_commit=False) as plain:
        assert await _setting(plain) in (None, "")  # a session with no tenant sees none


async def test_a_session_can_be_unscoped_again(engine: Any) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        set_session_tenant(session, str(uuid.uuid4()))
        set_session_tenant(session, None)
        assert await _setting(session) in (None, "")


# --- the token --------------------------------------------------------------------------------


def _request(authorization: str | None) -> Request:
    headers = [] if authorization is None else [(b"authorization", authorization.encode())]
    return Request({"type": "http", "headers": headers})


def test_the_tenant_travels_in_the_login_token_and_only_when_there_is_one() -> None:
    tenant = str(uuid.uuid4())
    with_tenant = CurrentUser("1", "A", Role.UNDERWRITER, tenant_id=tenant)
    without = CurrentUser("2", "B", Role.UNDERWRITER)
    assert decode_access_token(create_access_token(with_tenant)).tenant_id == tenant
    assert decode_access_token(create_access_token(without)).tenant_id is None
    # An existing three-field user still works (the field is optional).
    assert CurrentUser("3", "C", Role.ADMIN).tenant_id is None


def test_a_request_is_scoped_only_by_a_valid_bearer_token_with_a_tenant() -> None:
    tenant = str(uuid.uuid4())
    token = create_access_token(CurrentUser("1", "A", Role.UNDERWRITER, tenant_id=tenant))
    assert _request_tenant(_request(f"Bearer {token}")) == tenant
    assert _request_tenant(_request(f"bearer {token}")) == tenant
    assert _request_tenant(_request(None)) is None
    assert _request_tenant(_request(f"Basic {token}")) is None
    assert (
        _request_tenant(_request("Bearer not-a-token")) is None
    )  # the route's own auth rejects it
    plain = create_access_token(CurrentUser("2", "B", Role.UNDERWRITER))
    assert _request_tenant(_request(f"Bearer {plain}")) is None


async def test_logging_in_as_a_user_of_a_tenant_puts_the_tenant_in_the_token(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await seed(session, PASSWORD)
    tenant = (
        await session.execute(sa.text("INSERT INTO tenants (name) VALUES ('L') RETURNING id"))
    ).scalar_one()
    await session.execute(
        sa.text("UPDATE users SET tenant_id = :t WHERE username = 'underwriter'"), {"t": tenant}
    )
    tenant_login = await client.post(
        "/api/v1/auth/login", json={"username": "underwriter", "password": PASSWORD}
    )
    other_login = await client.post(
        "/api/v1/auth/login", json={"username": "lm_specialist", "password": PASSWORD}
    )
    assert decode_access_token(tenant_login.json()["access_token"]).tenant_id == str(tenant)
    assert decode_access_token(other_login.json()["access_token"]).tenant_id is None


# --- saying honestly whether it is in force ---------------------------------------------------


async def test_the_status_says_it_is_not_enforced_for_a_role_that_bypasses_it(
    session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    status = await rls_status(session)
    assert status.bypasses and not status.enforced  # the test database's role is a superuser
    assert "no tenants yet" in status.summary()
    await session.execute(sa.text("INSERT INTO tenants (name) VALUES ('L')"))
    status = await rls_status(session)
    assert status.tenants == 1
    assert "NOT enforced" in status.summary() and status.role in status.summary()


async def test_startup_logs_the_status_and_never_stops_the_api(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import app.db.session as session_module

    def broken() -> Any:
        raise RuntimeError("database is down")

    monkeypatch.setattr(session_module, "get_sessionmaker", broken)
    with caplog.at_level("INFO", logger="uvicorn.error"):
        await log_rls_status()  # does not raise
    assert "status unknown: RuntimeError" in caplog.text
