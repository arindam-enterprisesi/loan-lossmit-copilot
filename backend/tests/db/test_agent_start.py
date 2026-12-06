"""Starting the agents more than once, and two jobs working on one case.

Pressing "Run" again while a report is being written must not start a second run beside the first:
each run is minutes of model calls, and two at once ran the same analyses twice (one of them failed
on a duplicate key). So a start while one is active answers with that job, and a per-case lock makes
any other job that does reach the analyses wait for the first and then find them fresh.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.demo.loan_record import seed_loan_record
from app.db.enums import Role
from app.db.seed import case_id, seed
from app.services.case_lock import case_lock, case_lock_key
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.test_hardship_budget_api import DATA

DANIEL = case_id("Daniel Reyes — purchase")
ANGELA = case_id("Angela Whitfield — hardship")
ANGELA_LOAN = DATA["loan_record"]
UW = f"/api/v1/cases/{DANIEL}/underwriting-report"
RERUN = f"{UW}/latest/agents/critic/rerun"


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


@pytest.fixture
async def queue(fake_queue: FakeQueue) -> AsyncIterator[FakeQueue]:
    from app.main import app
    from app.services.queue import get_queue

    app.dependency_overrides[get_queue] = lambda: fake_queue
    try:
        yield fake_queue
    finally:
        app.dependency_overrides.pop(get_queue, None)


async def start(client: httpx.AsyncClient, url: str = UW, role: Role = Role.UNDERWRITER) -> str:
    response = await client.post(url, headers=auth_headers(role))
    assert response.status_code == 202, response.text
    return str(response.json()["job"]["id"])


# --- starting twice ----------------------------------------------------------------------------


async def test_a_second_start_while_the_first_is_active_answers_with_the_same_job(
    client: httpx.AsyncClient, queue: FakeQueue
) -> None:
    first = await start(client)
    second = await start(client)
    third = await start(client)

    assert first == second == third
    assert len([c for c in queue.calls if c[0] == "run_agents"]) == 1  # queued once


async def test_a_run_that_has_started_still_counts_as_active(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    first = await start(client)
    await session.execute(
        sa.text("UPDATE jobs SET status = 'running', stage = 'researching' WHERE id = :j"),
        {"j": first},
    )

    assert await start(client) == first


@pytest.mark.parametrize("status", ["succeeded", "failed"])
async def test_a_finished_run_does_not_block_a_new_one(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession, status: str
) -> None:
    first = await start(client)
    await session.execute(
        sa.text("UPDATE jobs SET status = :s WHERE id = :j"), {"s": status, "j": first}
    )

    second = await start(client)

    assert second != first
    assert len([c for c in queue.calls if c[0] == "run_agents"]) == 2


async def test_a_job_that_has_reported_nothing_for_the_window_is_not_active(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    first = await start(client)
    await session.execute(
        sa.text(
            "UPDATE jobs SET status = 'running', updated_at = now() - interval '3 hours' "
            "WHERE id = :j"
        ),
        {"j": first},
    )

    assert await start(client) != first  # a crashed worker must not block the case for ever


async def test_a_job_that_reported_a_few_minutes_ago_is_still_active(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    first = await start(client)
    await session.execute(
        sa.text(
            "UPDATE jobs SET status = 'running', updated_at = now() - interval '4 minutes' "
            "WHERE id = :j"
        ),
        {"j": first},
    )

    assert await start(client) == first  # a long step is not a lost worker


async def test_the_window_is_a_setting_and_a_crashed_worker_blocks_a_case_only_that_long(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    from app.agents.config import get_agents_config

    window = get_agents_config().jobs.active_window_seconds
    assert 60 <= window <= 900  # minutes, not the half hour a whole worker job may take
    first = await start(client)
    await session.execute(
        sa.text(
            "UPDATE jobs SET status = 'running', "
            "updated_at = now() - make_interval(secs => :s) WHERE id = :j"
        ),
        {"s": window + 30, "j": first},
    )

    assert await start(client) != first


async def test_a_run_on_another_case_is_not_blocked(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    await seed_loan_record(session, ANGELA, ANGELA_LOAN)
    daniel = await start(client)
    angela = await start(client, f"/api/v1/cases/{ANGELA}/lm-recommendation", Role.LOSS_MITIGATION)

    assert daniel != angela


async def test_a_re_run_while_a_report_is_being_written_answers_with_that_job(
    client: httpx.AsyncClient, queue: FakeQueue, session: AsyncSession
) -> None:
    from app.db.enums import AnalysisFeature
    from app.services import report_writer

    await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)  # to re-run
    running = await start(client)

    again = await start(client, RERUN)

    assert again == running
    assert len([c for c in queue.calls if c[0] == "run_agents"]) == 1


# --- the per-case lock -------------------------------------------------------------------------


def test_the_lock_key_is_stable_and_differs_between_cases() -> None:
    assert case_lock_key(DANIEL) == case_lock_key(DANIEL)
    assert case_lock_key(DANIEL) != case_lock_key(ANGELA)
    key = case_lock_key(uuid.UUID(int=2**127 - 1))
    assert -(2**63) <= key < 2**63  # a Postgres bigint


async def test_a_second_job_waits_for_the_first_to_finish_with_the_case(
    migrated_db_url: str,
) -> None:
    """Two real connections: while one holds the case's lock the other waits, and goes on as soon
    as the first is done."""
    engine = create_async_engine(migrated_db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    case = uuid.uuid4()
    order: list[str] = []
    release = asyncio.Event()

    async def first() -> None:
        async with case_lock(factory, case):
            order.append("first has it")
            await release.wait()
            order.append("first done")

    async def second() -> None:
        async with case_lock(factory, case):
            order.append("second has it")

    try:
        holding = asyncio.create_task(first())
        await asyncio.sleep(0.3)
        waiting = asyncio.create_task(second())
        await asyncio.sleep(0.5)
        assert order == ["first has it"]  # the second is waiting, not running beside it

        release.set()
        await asyncio.wait_for(asyncio.gather(holding, waiting), timeout=10)

        assert order == ["first has it", "first done", "second has it"]
    finally:
        await engine.dispose()


async def test_the_lock_is_released_when_the_work_inside_it_fails(migrated_db_url: str) -> None:
    engine = create_async_engine(migrated_db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    case = uuid.uuid4()

    async def failing() -> None:
        async with case_lock(factory, case):
            raise RuntimeError("the analysis blew up")

    try:
        with pytest.raises(RuntimeError):
            await failing()
        async with asyncio.timeout(5):  # would hang if the lock were still held
            async with case_lock(factory, case):
                pass
    finally:
        await engine.dispose()


async def test_ensure_inputs_holds_the_case_lock_while_it_decides_and_runs(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agents import prerequisites
    from app.agents.config import get_agents_config
    from app.db.enums import AnalysisFeature
    from tests.db.test_agent_inputs import Runners
    from tests.db.test_asset_api import seed_income_documents

    await seed_income_documents(session)
    held: list[int] = []
    original = Runners(monkeypatch).runner(AnalysisFeature.INCOME)

    async def watching(factory: Any, job_id: Any, run_id: Any, **options: Any) -> None:
        async with factory() as other:
            count = await other.scalar(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
            )
            held.append(int(count or 0))
        await original(factory, job_id, run_id, **options)

    kind, _ = prerequisites.RUNNERS[AnalysisFeature.INCOME]
    monkeypatch.setitem(prerequisites.RUNNERS, AnalysisFeature.INCOME, (kind, watching))
    inputs = get_agents_config().inputs.model_copy(update={"auto_run": True})

    await prerequisites.ensure_inputs(session_factory, DANIEL, None, inputs)

    assert held and held[0] >= 1  # the lock was held while the income analysis ran
