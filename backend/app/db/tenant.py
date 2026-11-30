"""Tells the database which tenant (lender) a request is for, so Row-Level Security can apply.

Every tenant-scoped table has a policy (migration 0032) that reads the transaction setting
``app.tenant_id``. This module sets it at the start of EVERY transaction of a session that has a
tenant (``session.info["tenant_id"]``), with ``set_config(..., true)``: the setting lives only as
long as that transaction, so a pooled connection can never carry one request's tenant into the
next.

Where no tenant is set (background jobs, the seed, tests, a user who belongs to no tenant) the
policies filter nothing, and rows that belong to no tenant stay visible to everyone: the database
behaves as it did before tenants. RLS only protects when the application's database role is
neither a superuser nor ``BYPASSRLS``; ``rls_status`` reports whether it is, and the API says so
at startup.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

console = logging.getLogger("uvicorn.error")


@event.listens_for(Session, "after_begin")
def _apply_tenant(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    tenant = session.info.get("tenant_id")
    if tenant:
        connection.execute(
            sa.text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": tenant}
        )


def set_session_tenant(session: AsyncSession, tenant_id: str | None) -> None:
    """Scope this session's transactions to a tenant (``None`` leaves them unscoped)."""
    if tenant_id:
        session.sync_session.info["tenant_id"] = tenant_id
    else:
        session.sync_session.info.pop("tenant_id", None)


@dataclass(frozen=True)
class RlsStatus:
    role: str
    bypasses: bool  # a superuser or BYPASSRLS role: policies are not applied to it
    tenants: int

    @property
    def enforced(self) -> bool:
        return not self.bypasses

    def summary(self) -> str:
        if self.tenants == 0:
            return "Row-Level Security: no tenants yet, so every request sees every row"
        if self.bypasses:
            return (
                f"Row-Level Security is NOT enforced: the database role {self.role!r} bypasses "
                f"it (superuser or BYPASSRLS) and {self.tenants} tenant(s) exist. Connect the "
                "API with an ordinary role for tenant isolation to apply."
            )
        return f"Row-Level Security is enforced for role {self.role!r} ({self.tenants} tenant(s))"


async def rls_status(session: AsyncSession) -> RlsStatus:
    row = (
        await session.execute(
            sa.text(
                "SELECT current_user AS role, (rolsuper OR rolbypassrls) AS bypasses, "
                "(SELECT count(*) FROM tenants) AS tenants "
                "FROM pg_roles WHERE rolname = current_user"
            )
        )
    ).one()
    return RlsStatus(role=row.role, bypasses=bool(row.bypasses), tenants=int(row.tenants))


async def log_rls_status() -> None:
    """One console line saying whether tenant isolation is really in force. Never raises."""
    from app.db.session import get_sessionmaker

    try:
        async with get_sessionmaker()() as session:
            status = await rls_status(session)
    except Exception as exc:  # the API must start even if the database is not up yet
        console.warning("Row-Level Security status unknown: %s", type(exc).__name__)
        return
    (console.warning if status.tenants and status.bypasses else console.info)(status.summary())
