"""One job at a time per case, as a Postgres advisory lock.

Two jobs for the same case (two clicks, two tabs) would each find a result missing and compute it
side by side, and the second to write would hit the first's rows. With the lock the second waits,
then finds the result current and does nothing. The lock is a transaction-level advisory lock, so it
is released when its transaction ends, however it ends, and a crashed worker cannot leave it held
(its connection goes and the lock with it).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

LOCK_NAMESPACE = 0x4147454E  # "AGEN": keeps these locks apart from any other advisory lock
DRAFTS_NAMESPACE = 0x44524654  # "DRFT"


def case_lock_key(case_id: uuid.UUID) -> int:
    """The case's advisory-lock key: a stable Postgres bigint."""
    return int.from_bytes(case_id.bytes[:8], "big", signed=True) ^ LOCK_NAMESPACE


async def lock_case(session: AsyncSession, case_id: uuid.UUID) -> None:
    """Take the case's lock in the session's transaction; its commit or rollback releases it."""
    await session.execute(
        sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": case_lock_key(case_id)}
    )


async def lock_drafts(session: AsyncSession, case_id: uuid.UUID) -> None:
    """As ``lock_case``, for changes to the case's drafts only. A pipeline pass holds the case's
    lock for as long as its agents work, and a person editing a letter must not wait for that."""
    await session.execute(
        sa.text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": case_lock_key(case_id) ^ LOCK_NAMESPACE ^ DRAFTS_NAMESPACE},
    )


@asynccontextmanager
async def case_lock(
    factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> AsyncIterator[None]:
    """Hold the case's lock for the block, in a session of its own, so the work inside may commit
    as often as it likes."""
    async with factory() as session:
        await lock_case(session, case_id)
        try:
            yield
        finally:
            await session.commit()  # ends the transaction, which releases the lock
