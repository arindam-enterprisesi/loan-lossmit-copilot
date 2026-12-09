"""Who is calling, and may they? Used by every router.

The user comes only from the bearer token: no endpoint takes them from the request. The
role and whether the account is on are read from the database on each request, so a change
applies at once. Routes ask for a permission (config/auth.yaml), not for a role.

    router = APIRouter(dependencies=[Depends(require_permission(Permission.STAFF))])
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import lru_cache
from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError, forbidden, unauthorized
from app.db.enums import CaseStatus, Permission
from app.db.models import Case, User
from app.db.session import get_session
from app.services import second_review
from app.services.auth_config import can
from app.services.security import CurrentUser, TokenError, decode_access_token
from app.storage import Storage

# auto_error=False so a missing token gives our contract-shaped 401, not FastAPI's default.
_bearer = HTTPBearer(auto_error=False)


AccountLookup = Callable[[CurrentUser], Awaitable[CurrentUser | None]]


async def get_account_lookup(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AccountLookup:
    """The token's user as the database has them now, or None when the account is gone or off."""

    async def lookup(claims: CurrentUser) -> CurrentUser | None:
        try:
            key = uuid.UUID(claims.id)
        except ValueError:
            return None
        row = (
            await session.execute(
                sa.select(User.role, User.name).where(User.id == key, User.is_active)
            )
        ).one_or_none()
        return replace(claims, role=row[0], name=row[1]) if row is not None else None

    return lookup


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    lookup: Annotated[AccountLookup, Depends(get_account_lookup)],
) -> CurrentUser:
    if credentials is None:
        raise unauthorized()
    try:
        claims = decode_access_token(credentials.credentials)
    except TokenError:
        raise unauthorized() from None
    user = await lookup(claims)
    if user is None:
        raise unauthorized()
    return user


def require_permission(
    permission: Permission,
) -> Callable[[CurrentUser], Awaitable[CurrentUser]]:
    """A dependency that allows the roles holding ``permission`` (403 otherwise)."""

    async def dependency(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if not can(user.role, permission):
            raise forbidden()
        return user

    return dependency


def case_not_found() -> ApiError:
    return ApiError(404, "not_found", "Case not found")


async def require_open_file(session: AsyncSession, case_id: uuid.UUID) -> None:
    """409 once an outcome is recorded or the borrower has withdrawn."""
    status = await session.scalar(sa.select(Case.status).where(Case.id == case_id))
    if status == CaseStatus.WITHDRAWN:
        raise ApiError(409, "file_locked", "The borrower withdrew this application.")
    if status == CaseStatus.OUTCOME_RECORDED:
        raise ApiError(409, "file_locked", "An outcome is recorded. Reopen the file to change it.")


async def require_may_change(session: AsyncSession, case_id: uuid.UUID, user: CurrentUser) -> None:
    """409 while a second review is outstanding, for anyone but the first reviewer. Called by
    every action that can change the rule results, the report or a draft, once the caller is
    known to see the case and to hold a role that may act."""
    await require_open_file(session, case_id)
    try:
        await second_review.require_may_change(session, case_id, user)
    except second_review.SecondReviewInProgressError as exc:
        raise ApiError(409, exc.code, str(exc)) from None


def _case_id(case_id: str) -> uuid.UUID:
    """A malformed ID is a 404, like an unknown one (the contract lists no 422 here)."""
    try:
        return uuid.UUID(case_id)
    except ValueError:
        raise case_not_found() from None


CaseIdPath = Annotated[uuid.UUID, Depends(_case_id)]


@lru_cache
def get_storage() -> Storage:
    """The S3 wrapper (tests override this with a moto-backed one)."""
    return Storage()
