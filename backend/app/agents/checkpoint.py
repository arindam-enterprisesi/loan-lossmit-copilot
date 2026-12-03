"""Our checkpoint saver for the agent graph: Postgres, behind tenant security, one thread per run.

LangGraph keeps the graph's state after each step (a checkpoint) and the writes a task made in a
step. This saver stores both in ``agent_checkpoints`` and ``agent_checkpoint_writes`` (migration
0033) instead of the library's own tables, so they carry the run's case and tenant, sit behind the
same row-level security as the rest of the case, and go when the run goes.

The thread is the analysis run (``thread_id`` is its ID). Only the async methods are implemented:
the agents run in the worker's event loop. The saver uses the session it is given, so the graph's
state is saved in the same transaction as the run it belongs to; call the graph with
``durability="sync"`` so a checkpoint is written before the next step starts using that session.
A lock keeps the saver's own statements from overlapping.

With ``commit`` (loss mitigation) the saver also commits after each store, so a step's own rows and
the checkpoint that says it finished are kept even when the job fails later, and resume has
somewhere to carry on from. Without it a failed job rolls both back.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import sqlalchemy as sa
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    RunnableConfig,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentCheckpoint, AgentCheckpointWrite

CHECKPOINT_KEY = "uq_agent_checkpoints_run_id_checkpoint_ns_checkpoint_id"
WRITE_KEY = "uq_agent_checkpoint_writes_run_ns_checkpoint_task_idx"


def _json_safe(value: Any) -> dict[str, Any]:
    """Metadata as plain JSON (anything that is not becomes its text)."""
    safe: dict[str, Any] = json.loads(json.dumps(value, default=str))
    return safe


class PgCheckpointSaver(BaseCheckpointSaver[str]):
    def __init__(
        self, session: AsyncSession, lock: asyncio.Lock | None = None, *, commit: bool = False
    ) -> None:
        super().__init__()
        self._session = session
        self._commit = commit
        # Shared with everything else that uses the session (``AgentContext.lock``), so a step
        # writing to the run log and the saver writing a checkpoint never overlap.
        self._lock = lock or asyncio.Lock()

    # --- reading -------------------------------------------------------------------------------

    async def _writes(
        self, run_id: uuid.UUID, ns: str, checkpoint_id: str
    ) -> list[tuple[str, str, Any]]:
        rows = (
            await self._session.execute(
                sa.select(AgentCheckpointWrite)
                .where(
                    AgentCheckpointWrite.run_id == run_id,
                    AgentCheckpointWrite.checkpoint_ns == ns,
                    AgentCheckpointWrite.checkpoint_id == checkpoint_id,
                )
                .order_by(
                    AgentCheckpointWrite.task_path,
                    AgentCheckpointWrite.task_id,
                    AgentCheckpointWrite.idx,
                )
            )
        ).scalars()
        return [
            (w.task_id, w.channel, self.serde.loads_typed((w.type or "", w.blob))) for w in rows
        ]

    async def _tuple(self, row: AgentCheckpoint) -> CheckpointTuple:
        thread_id = str(row.run_id)

        def address(checkpoint_id: str) -> RunnableConfig:
            return {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            }

        checkpoint: Checkpoint = self.serde.loads_typed((row.type or "", row.checkpoint))
        return CheckpointTuple(
            config=address(row.checkpoint_id),
            checkpoint=checkpoint,
            metadata=row.checkpoint_metadata,  # type: ignore[arg-type]
            parent_config=(address(row.parent_checkpoint_id) if row.parent_checkpoint_id else None),
            pending_writes=await self._writes(row.run_id, row.checkpoint_ns, row.checkpoint_id),
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        configurable = config["configurable"]
        run_id = uuid.UUID(str(configurable["thread_id"]))
        ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        query = sa.select(AgentCheckpoint).where(
            AgentCheckpoint.run_id == run_id, AgentCheckpoint.checkpoint_ns == ns
        )
        if checkpoint_id:
            query = query.where(AgentCheckpoint.checkpoint_id == checkpoint_id)
        else:
            query = query.order_by(AgentCheckpoint.checkpoint_id.desc()).limit(1)
        async with self._lock:
            row = (await self._session.execute(query)).scalars().first()
            return await self._tuple(row) if row is not None else None

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        query = sa.select(AgentCheckpoint)
        if config is not None:
            configurable = config["configurable"]
            query = query.where(
                AgentCheckpoint.run_id == uuid.UUID(str(configurable["thread_id"])),
                AgentCheckpoint.checkpoint_ns == configurable.get("checkpoint_ns", ""),
            )
            if checkpoint_id := get_checkpoint_id(config):
                query = query.where(AgentCheckpoint.checkpoint_id == checkpoint_id)
        if filter:
            query = query.where(AgentCheckpoint.checkpoint_metadata.contains(filter))
        if before is not None and (before_id := get_checkpoint_id(before)):
            query = query.where(AgentCheckpoint.checkpoint_id < before_id)
        query = query.order_by(AgentCheckpoint.checkpoint_id.desc())
        if limit is not None:
            query = query.limit(limit)
        async with self._lock:
            rows = (await self._session.execute(query)).scalars().all()
            tuples = [await self._tuple(row) for row in rows]
        for item in tuples:
            yield item

    # --- writing -------------------------------------------------------------------------------

    async def _commit_if_asked(self) -> None:
        """Called under the lock, so nothing else is using the session while it commits."""
        if self._commit:
            await self._session.commit()

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        configurable = config["configurable"]
        run_id = uuid.UUID(str(configurable["thread_id"]))
        ns = configurable.get("checkpoint_ns", "")
        type_, blob = self.serde.dumps_typed(checkpoint)
        values = {
            "run_id": run_id,
            "checkpoint_ns": ns,
            "checkpoint_id": checkpoint["id"],
            "parent_checkpoint_id": configurable.get("checkpoint_id"),
            "type": type_,
            "checkpoint": blob,
            "checkpoint_metadata": _json_safe(get_checkpoint_metadata(config, metadata)),
        }
        statement = pg_insert(AgentCheckpoint).values(**values)
        statement = statement.on_conflict_do_update(
            constraint=CHECKPOINT_KEY,
            set_={
                key: statement.excluded[key]
                for key in ("parent_checkpoint_id", "type", "checkpoint", "checkpoint_metadata")
            },
        )
        # The case and tenant are filled from the run by a trigger.
        async with self._lock:
            await self._session.execute(statement)
            await self._commit_if_asked()
        return {
            "configurable": {
                "thread_id": str(run_id),
                "checkpoint_ns": ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        configurable = config["configurable"]
        run_id = uuid.UUID(str(configurable["thread_id"]))
        ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = str(configurable["checkpoint_id"])
        async with self._lock:
            for position, (channel, value) in enumerate(writes):
                type_, blob = self.serde.dumps_typed(value)
                special = channel in WRITES_IDX_MAP
                statement = pg_insert(AgentCheckpointWrite).values(
                    run_id=run_id,
                    checkpoint_ns=ns,
                    checkpoint_id=checkpoint_id,
                    task_id=task_id,
                    task_path=task_path,
                    idx=WRITES_IDX_MAP.get(channel, position),
                    channel=channel,
                    type=type_,
                    blob=blob,
                )
                if special:  # an error or interrupt is replaced; an ordinary write is kept once
                    statement = statement.on_conflict_do_update(
                        constraint=WRITE_KEY,
                        set_={key: statement.excluded[key] for key in ("channel", "type", "blob")},
                    )
                else:
                    statement = statement.on_conflict_do_nothing(constraint=WRITE_KEY)
                await self._session.execute(statement)
            await self._commit_if_asked()

    async def adelete_thread(self, thread_id: str) -> None:
        run_id = uuid.UUID(thread_id)
        async with self._lock:
            for table in (AgentCheckpointWrite, AgentCheckpoint):
                await self._session.execute(sa.delete(table).where(table.run_id == run_id))
