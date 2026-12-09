"""Current-user dependency and permission checks. No database needed.

These tests mount throwaway routers built with the same ``require_permission`` dependency
the feature routers use, and trust the token in place of the account lookup (which has its own
tests in tests/db/test_account_access.py).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
import pytest
import pytest_asyncio
from fastapi import APIRouter, Depends, FastAPI

from app.api.deps import (
    AccountLookup,
    get_account_lookup,
    get_current_user,
    require_permission,
)
from app.api.errors import register_error_handlers
from app.db.enums import Permission, Role
from app.services.auth_config import can
from app.services.security import CurrentUser, create_access_token

USERS = {
    role: CurrentUser(id=f"id-{role.value}", name=role.value.title(), role=role) for role in Role
}

# path -> (the permission it asks for, the roles that hold it)
ROUTES = {
    "/underwriting/ping": (Permission.UNDERWRITING_REVIEW, {Role.UNDERWRITER, Role.ADMIN}),
    "/loss-mitigation/ping": (Permission.LOSS_MITIGATION_ACT, {Role.LOSS_MITIGATION, Role.ADMIN}),
    "/shared/ping": (Permission.STAFF, {Role.UNDERWRITER, Role.LOSS_MITIGATION, Role.ADMIN}),
}


def _router(prefix: str, permission: Permission) -> APIRouter:
    router = APIRouter(prefix=prefix, dependencies=[Depends(require_permission(permission))])

    @router.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "true"}

    return router


async def _trust_the_token() -> AccountLookup:
    async def lookup(claims: CurrentUser) -> CurrentUser:
        return claims

    return lookup


def _app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.dependency_overrides[get_account_lookup] = _trust_the_token
    for path, (permission, _) in ROUTES.items():
        app.include_router(_router(path.removesuffix("/ping"), permission))

    @app.get("/me")
    async def me(user: Annotated[CurrentUser, Depends(get_current_user)]) -> dict[str, str]:
        return {"id": user.id, "name": user.name, "role": user.role.value}

    return app


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _bearer(user: CurrentUser) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user)}"}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("path", list(ROUTES))
async def test_each_role_against_each_router(
    client: httpx.AsyncClient, role: Role, path: str
) -> None:
    response = await client.get(path, headers=_bearer(USERS[role]))
    if role in ROUTES[path][1]:
        assert response.status_code == 200
    else:
        assert response.status_code == 403
        assert response.json() == {
            "code": "forbidden",
            "message": "Your role cannot access this resource",
        }


@pytest.mark.parametrize("permission", list(Permission))
def test_admin_holds_every_staff_permission_and_a_borrower_none(permission: Permission) -> None:
    portal_only = permission is Permission.BORROWER_APPLY
    assert can(Role.ADMIN, permission) is not portal_only
    assert can(Role.BORROWER, permission) is portal_only


async def test_current_user_comes_from_the_token(client: httpx.AsyncClient) -> None:
    response = await client.get("/me", headers=_bearer(USERS[Role.LOSS_MITIGATION]))
    assert response.json() == {
        "id": "id-loss_mitigation",
        "name": "Loss_Mitigation",
        "role": "loss_mitigation",
    }


async def test_missing_token_is_401_in_the_contract_shape(client: httpx.AsyncClient) -> None:
    response = await client.get("/underwriting/ping")
    assert response.status_code == 401
    assert response.json() == {"code": "unauthorized", "message": "Missing or invalid token"}
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    ["Bearer", "Bearer not-a-jwt", "Basic dXNlcjpwYXNz", "bearer", "Token abc"],
)
async def test_bad_authorization_header_is_401(client: httpx.AsyncClient, header: str) -> None:
    response = await client.get("/me", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_expired_token_is_401(client: httpx.AsyncClient) -> None:
    old = datetime.now(UTC) - timedelta(days=2)
    token = create_access_token(USERS[Role.ADMIN], expires_minutes=5, now=old)
    response = await client.get("/shared/ping", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_token_from_another_secret_is_401(client: httpx.AsyncClient) -> None:
    token = create_access_token(USERS[Role.ADMIN], secret="not-our-secret")
    response = await client.get("/shared/ping", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_unknown_path_uses_the_contract_error_shape(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")
    assert response.status_code == 404
    assert set(response.json()) == {"code", "message"}
    assert response.json()["code"] == "not_found"
