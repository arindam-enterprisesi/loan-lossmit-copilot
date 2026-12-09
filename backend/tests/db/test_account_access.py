"""The role and whether the account is on come from the database on every request."""

from __future__ import annotations

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_account_lookup
from app.db.seed import keep_only_admin_accounts, seed
from app.main import app

PASSWORD = "test-password-123"


async def _login(client: httpx.AsyncClient, username: str) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )


async def _headers(client: httpx.AsyncClient, session: AsyncSession) -> dict[str, str]:
    app.dependency_overrides.pop(get_account_lookup)
    await seed(session, PASSWORD)
    token = (await _login(client, "underwriter")).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_switching_an_account_off_stops_its_token_at_once(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    headers = await _headers(client, session)
    assert (await client.get("/api/v1/cases", headers=headers)).status_code == 200
    await session.execute(sa.text("UPDATE users SET is_active = false"))
    assert (await client.get("/api/v1/cases", headers=headers)).status_code == 401
    assert (await _login(client, "underwriter")).status_code == 401


async def test_a_role_change_applies_to_a_token_already_issued(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    headers = await _headers(client, session)
    await session.execute(
        sa.text("UPDATE users SET role = 'borrower' WHERE username = 'underwriter'")
    )
    assert (await client.get("/api/v1/cases", headers=headers)).status_code == 403


async def test_only_admin_accounts_stay_on_in_the_demo(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await seed(session, PASSWORD)
    await keep_only_admin_accounts(session)
    assert (await _login(client, "admin")).status_code == 200
    assert (await _login(client, "admin2")).status_code == 200
    assert (await _login(client, "underwriter")).status_code == 401
    assert (await _login(client, "lm_specialist")).status_code == 401
