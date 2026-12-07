"""Async engine and session factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db import set_aside  # noqa: F401  (registers the set-aside rule)
from app.db.tenant import set_session_tenant
from app.services.security import TokenError, decode_access_token
from app.settings import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, scoped to the caller's tenant.

    The tenant comes from the bearer token's ``tid`` claim (a token that is missing or invalid is
    simply unscoped here; the route's own auth dependency still rejects it). Row-Level Security then
    shows the session only that tenant's rows (app/db/tenant.py).
    """
    async with get_sessionmaker()() as session:
        set_session_tenant(session, _request_tenant(request))
        yield session


def _request_tenant(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        return decode_access_token(token).tenant_id
    except TokenError:
        return None
