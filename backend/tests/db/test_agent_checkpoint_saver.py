"""Our checkpoint saver (``app.agents.checkpoint``) against the real ``agent_checkpoints`` tables.

LangGraph asks a saver to keep the graph's state after each step (a checkpoint) and the writes a
task made in a step. The thread is the analysis run, so a stopped run can carry on and its history
can be read back. These tests use the saver the way LangGraph does: put, get the latest or a named
one, list newest first, and drop a thread.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from langgraph.checkpoint.base import RunnableConfig, empty_checkpoint
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.agents.checkpoint import PgCheckpointSaver

NS = ""


async def _run(conn: AsyncConnection, case: uuid.UUID) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'underwriting') RETURNING id"
        ),
        {"c": case},
    )
    return result.scalar_one()


def config_for(run: uuid.UUID, checkpoint_id: str | None = None) -> RunnableConfig:
    configurable: dict[str, Any] = {"thread_id": str(run), "checkpoint_ns": NS}
    if checkpoint_id:
        configurable["checkpoint_id"] = checkpoint_id
    return {"configurable": configurable}


def meta(step: int, source: str = "loop") -> dict[str, Any]:
    return {"source": source, "step": step, "parents": {}}


def checkpoint_with(**values: Any) -> Any:
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = dict(values)
    return checkpoint


@pytest.fixture
def saver(session: AsyncSession) -> PgCheckpointSaver:
    return PgCheckpointSaver(session)


@pytest.fixture
async def run(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    return await _run(conn, case_id)


async def _put(
    saver: PgCheckpointSaver, run: uuid.UUID, step: int, parent: str | None = None, **values: Any
) -> RunnableConfig:
    return await saver.aput(config_for(run, parent), checkpoint_with(**values), meta(step), {})


# --- put and get -------------------------------------------------------------------------------


async def test_a_checkpoint_reads_back_with_its_state_and_metadata(
    saver: PgCheckpointSaver, run: uuid.UUID
) -> None:
    saved = await _put(saver, run, 0, draft={"conditions": ["Provide page 3."]}, failed={})

    got = await saver.aget_tuple(saved)

    assert got is not None
    assert got.config["configurable"]["checkpoint_id"] == saved["configurable"]["checkpoint_id"]
    assert got.checkpoint["channel_values"] == {
        "draft": {"conditions": ["Provide page 3."]},
        "failed": {},
    }
    assert got.metadata["step"] == 0 and got.metadata["source"] == "loop"
    assert got.parent_config is None and got.pending_writes == []


async def test_without_a_checkpoint_id_the_newest_is_returned(
    saver: PgCheckpointSaver, run: uuid.UUID
) -> None:
    first = await _put(saver, run, 0, n=1)
    second = await _put(saver, run, 1, first["configurable"]["checkpoint_id"], n=2)

    latest = await saver.aget_tuple(config_for(run))

    assert latest is not None
    assert latest.checkpoint["channel_values"] == {"n": 2}
    assert latest.config["configurable"]["checkpoint_id"] == second["configurable"]["checkpoint_id"]
    assert latest.parent_config is not None
    assert (
        latest.parent_config["configurable"]["checkpoint_id"]
        == first["configurable"]["checkpoint_id"]
    )


async def test_a_run_with_no_checkpoints_has_none(saver: PgCheckpointSaver, run: uuid.UUID) -> None:
    assert await saver.aget_tuple(config_for(run)) is None
    assert await saver.aget_tuple(config_for(run, "no-such-checkpoint")) is None


async def test_saving_the_same_checkpoint_again_replaces_it(
    saver: PgCheckpointSaver, run: uuid.UUID, conn: AsyncConnection
) -> None:
    checkpoint = checkpoint_with(n=1)
    await saver.aput(config_for(run), checkpoint, meta(0), {})
    checkpoint["channel_values"] = {"n": 2}
    await saver.aput(config_for(run), checkpoint, meta(0), {})

    rows = await conn.scalar(sa.text("SELECT count(*) FROM agent_checkpoints"))
    got = await saver.aget_tuple(config_for(run))
    assert rows == 1 and got is not None and got.checkpoint["channel_values"] == {"n": 2}


async def test_the_rows_take_the_case_and_tenant_of_their_run(
    saver: PgCheckpointSaver, run: uuid.UUID, conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    await _put(saver, run, 0, n=1)

    row = (await conn.execute(sa.text("SELECT case_id, tenant_id FROM agent_checkpoints"))).one()
    assert (row.case_id, row.tenant_id) == (case_id, None)


# --- pending writes ----------------------------------------------------------------------------


async def test_the_writes_of_a_step_come_back_with_their_checkpoint_in_order(
    saver: PgCheckpointSaver, run: uuid.UUID
) -> None:
    saved = await _put(saver, run, 0, n=1)
    await saver.aput_writes(saved, [("research", {"references": []}), ("failed", {})], "task-a")
    await saver.aput_writes(saved, [("draft", {"conditions": []})], "task-b")

    got = await saver.aget_tuple(saved)

    assert got is not None
    assert got.pending_writes == [
        ("task-a", "research", {"references": []}),
        ("task-a", "failed", {}),
        ("task-b", "draft", {"conditions": []}),
    ]


async def test_a_write_made_twice_is_kept_once_but_an_error_is_replaced(
    saver: PgCheckpointSaver, run: uuid.UUID
) -> None:
    saved = await _put(saver, run, 0, n=1)
    await saver.aput_writes(saved, [("draft", {"v": 1})], "task-a")
    await saver.aput_writes(saved, [("draft", {"v": 2})], "task-a")  # a replay: the first stands
    await saver.aput_writes(saved, [("__error__", "first")], "task-a")
    await saver.aput_writes(saved, [("__error__", "second")], "task-a")  # an error is overwritten

    got = await saver.aget_tuple(saved)

    assert got is not None
    values = {channel: value for _, channel, value in got.pending_writes}
    assert values == {"draft": {"v": 1}, "__error__": "second"}


# --- listing and deleting ----------------------------------------------------------------------


async def test_the_history_lists_newest_first_and_can_be_limited_and_filtered(
    saver: PgCheckpointSaver, run: uuid.UUID
) -> None:
    first = await _put(saver, run, 0, n=0)
    second = await _put(saver, run, 1, first["configurable"]["checkpoint_id"], n=1)
    await _put(saver, run, 2, second["configurable"]["checkpoint_id"], n=2)

    everything = [t async for t in saver.alist(config_for(run))]
    two = [t async for t in saver.alist(config_for(run), limit=2)]
    step_one = [t async for t in saver.alist(config_for(run), filter={"step": 1})]
    before = [t async for t in saver.alist(config_for(run), before=second)]

    assert [t.checkpoint["channel_values"]["n"] for t in everything] == [2, 1, 0]
    assert [t.checkpoint["channel_values"]["n"] for t in two] == [2, 1]
    assert [t.checkpoint["channel_values"]["n"] for t in step_one] == [1]
    assert [t.checkpoint["channel_values"]["n"] for t in before] == [0]


async def test_one_runs_history_never_includes_another_runs(
    saver: PgCheckpointSaver, run: uuid.UUID, conn: AsyncConnection, case_id: uuid.UUID
) -> None:
    other = await _run(conn, case_id)
    await _put(saver, run, 0, n=1)
    await _put(saver, other, 0, n=99)

    mine = [t async for t in saver.alist(config_for(run))]

    assert [t.checkpoint["channel_values"]["n"] for t in mine] == [1]


async def test_deleting_a_thread_removes_its_checkpoints_and_writes(
    saver: PgCheckpointSaver, run: uuid.UUID, conn: AsyncConnection
) -> None:
    saved = await _put(saver, run, 0, n=1)
    await saver.aput_writes(saved, [("draft", {})], "task-a")

    await saver.adelete_thread(str(run))

    assert await saver.aget_tuple(config_for(run)) is None
    for table in ("agent_checkpoints", "agent_checkpoint_writes"):
        assert await conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0


# --- committing with the checkpoint (loss mitigation) -------------------------------------------


async def _note(session: AsyncSession, case: uuid.UUID) -> None:
    """A row written in the same transaction as the checkpoint, standing for a step's own rows."""
    await session.execute(
        sa.text("INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'lm_recommendation')"),
        {"c": case},
    )


async def _counts(conn: AsyncConnection) -> tuple[int, int, int]:
    async def count(sql: str) -> int:
        return int(await conn.scalar(sa.text(sql)) or 0)

    return (
        await count("SELECT count(*) FROM analysis_runs WHERE feature = 'lm_recommendation'"),
        await count("SELECT count(*) FROM agent_checkpoints"),
        await count("SELECT count(*) FROM agent_checkpoint_writes"),
    )


async def test_a_committing_saver_keeps_the_step_and_its_checkpoint_when_the_job_fails(
    session: AsyncSession, conn: AsyncConnection, case_id: uuid.UUID, run: uuid.UUID
) -> None:
    saver = PgCheckpointSaver(session, commit=True)

    await _note(session, case_id)
    saved = await _put(saver, run, 0, n=1)
    await session.rollback()  # what a failed job does
    assert await _counts(conn) == (1, 1, 0)

    await _note(session, case_id)
    await saver.aput_writes(saved, [("draft", {})], "task-a")
    await session.rollback()
    assert await _counts(conn) == (2, 1, 1)


async def test_by_default_a_failed_job_still_takes_its_checkpoints_with_it(
    session: AsyncSession, conn: AsyncConnection, case_id: uuid.UUID, run: uuid.UUID
) -> None:
    saver = PgCheckpointSaver(session)

    await _note(session, case_id)
    saved = await _put(saver, run, 0, n=1)
    await saver.aput_writes(saved, [("draft", {})], "task-a")
    await session.rollback()

    assert await _counts(conn) == (0, 0, 0)
