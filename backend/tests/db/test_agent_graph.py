"""The agents as a LangGraph graph (plan step 3): the same three agents, the same results, plus
a checkpoint after every step, a stage for each step and a way to carry on after a crash.

``tests/db/test_agents.py`` is the behaviour contract (it must stay green unchanged); these tests
cover what the graph adds. The thread is the analysis run, so a run's history can be read back and
a stopped run resumed without asking the model for work it already did.
"""

from __future__ import annotations

from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.checkpoint import PgCheckpointSaver
from app.agents.jobs import run_agents_job
from app.agents.underwriting.run import latest_underwriting_run, run_underwriting
from app.db.enums import AgentName, AnalysisFeature, JobStatus
from app.db.models import AgentRun, AnalysisRun, Job, ReviewCondition
from app.db.seed import seed
from app.llm.models import model_override
from app.services import report_writer
from tests.db.test_agents import (  # noqa: F401  (classic_researcher is an autouse fixture)
    BAD_DRAFT,
    DANIEL,
    GOOD_DRAFT,
    RoutingModel,
    classic_researcher,
    gateway,
    stored_assets,
    writing,
)


def classic() -> Any:
    """The guideline assistant of the classic Researcher (the one call that is not an agent)."""
    return gateway(RoutingModel([]))


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


class Stages:
    """Collects the stage and progress each step reports."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, float]] = []

    async def __call__(self, stage: str, progress: float) -> None:
        self.seen.append((stage, progress))


async def _checkpoints(session: AsyncSession, run: AnalysisRun) -> list[Any]:
    saver = PgCheckpointSaver(session)
    return [t async for t in saver.alist({"configurable": {"thread_id": str(run.id)}})]


async def _agent_rows(session: AsyncSession, run_id: Any) -> int:
    count = await session.scalar(
        sa.select(sa.func.count(AgentRun.id)).where(AgentRun.run_id == run_id)
    )
    assert count is not None
    return count


# --- progress ----------------------------------------------------------------------------------


async def test_each_step_reports_its_stage_with_rising_progress(session: AsyncSession) -> None:
    await stored_assets(session)
    stages = Stages()

    with model_override(writing(BAD_DRAFT, GOOD_DRAFT).factory):
        await run_underwriting(session, DANIEL, gateway=classic(), progress=stages)

    names = [s for s, _ in stages.seen]
    # The Critic sent the draft back once, so the Writer's second go has its own stage.
    assert names == ["researching", "writing", "checking", "redrafting", "guardrails", "report"]
    values = [p for _, p in stages.seen]
    assert values == sorted(values) and values[0] > 0 and values[-1] < 1


async def test_a_step_that_is_skipped_reports_no_stage(session: AsyncSession) -> None:
    await stored_assets(session)
    stages = Stages()

    with model_override(writing(GOOD_DRAFT).factory):
        await run_underwriting(session, DANIEL, gateway=classic(), progress=stages)

    assert "redrafting" not in [s for s, _ in stages.seen]  # the Critic passed the first draft


async def test_a_progress_report_that_fails_never_fails_the_run(session: AsyncSession) -> None:
    await stored_assets(session)

    async def broken(stage: str, progress: float) -> None:
        raise RuntimeError("the job row is locked")

    with model_override(writing(GOOD_DRAFT).factory):
        report = await run_underwriting(session, DANIEL, gateway=classic(), progress=broken)

    assert report.version == 1


# --- checkpoints -------------------------------------------------------------------------------


async def test_a_run_leaves_a_checkpoint_per_step_ending_with_the_report(
    session: AsyncSession,
) -> None:
    await stored_assets(session)

    with model_override(writing(BAD_DRAFT, GOOD_DRAFT).factory):
        report = await run_underwriting(session, DANIEL, gateway=classic())
    run = await session.get(AnalysisRun, report.run_id)
    assert run is not None
    history = await _checkpoints(session, run)

    assert len(history) >= 6  # the input, then one after each step
    newest = history[0]
    assert newest.checkpoint["channel_values"]["report_id"] == str(report.id)
    # The state the graph carries holds outputs and checks, not the database session or model.
    assert set(newest.checkpoint["channel_values"]) >= {"research", "draft", "critic", "failed"}


async def test_a_run_stopped_before_its_report_carries_on_without_asking_the_model_again(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stored_assets(session)
    team = writing(BAD_DRAFT, GOOD_DRAFT)
    real = report_writer.write_report
    calls = {"n": 0}

    async def dies_once(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("the worker was stopped")
        return await real(*args, **kwargs)

    monkeypatch.setattr(report_writer, "write_report", dies_once)

    with model_override(team.factory), pytest.raises(RuntimeError, match="stopped"):
        await run_underwriting(session, DANIEL, gateway=classic())
    run = await latest_underwriting_run(session, DANIEL)
    assert run is not None
    asked_before, rows_before = dict(team.asked), await _agent_rows(session, run.id)

    with model_override(team.factory):
        report = await run_underwriting(session, DANIEL, run=run, resume=True, gateway=classic())

    assert report.run_id == run.id and report.version == 1
    assert team.asked == asked_before  # nothing was asked of the model again
    assert await _agent_rows(session, run.id) == rows_before  # and no agent attempt was repeated
    assert report.guardrail_results["critic_returned_draft"] is True  # the state came back whole
    assert [c.text for c in await _conditions(session, report.id)] == [
        "Provide the source of the large transfer."
    ]


async def _conditions(session: AsyncSession, report_id: Any) -> list[Any]:
    rows = await session.execute(
        sa.select(ReviewCondition)
        .where(ReviewCondition.report_id == report_id)
        .order_by(ReviewCondition.position)
    )
    return list(rows.scalars())


async def test_resuming_a_run_that_never_started_says_so(session: AsyncSession) -> None:
    await stored_assets(session)
    run = await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)

    with pytest.raises(LookupError, match="checkpoint"):
        await run_underwriting(session, DANIEL, run=run, resume=True, gateway=classic())


# --- one run, several invocations ---------------------------------------------------------------


async def test_a_second_invocation_on_the_same_run_starts_clean(session: AsyncSession) -> None:
    """A re-run is a new pass through the graph on the same thread: nothing the first pass left in
    the state may show up in the second."""
    await stored_assets(session)
    first_team = writing(BAD_DRAFT)  # the removals and the critic's verdict of the first
    with model_override(first_team.factory):
        first = await run_underwriting(session, DANIEL, gateway=classic())
    assert first.guardrail_results["removed"]  # the first pass had something to say
    run = await session.get(AnalysisRun, first.run_id)

    with model_override(writing(GOOD_DRAFT, fail={"writer"}).factory):
        second = await run_underwriting(
            session, DANIEL, run=run, rerun=AgentName.WRITER, gateway=classic()
        )

    # No draft this time, so no checks ran: only what failed is recorded, nothing left over.
    assert second.guardrail_results == {"agents_failed": {"writer": "AgentModelError"}}
    assert second.sections["potential_risks"] == ["not available"]


# --- the worker job ----------------------------------------------------------------------------


async def test_the_job_shows_the_stage_each_step_reports(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job row (what the frontend polls) follows the graph step by step, and the final state
    is still written by the job itself."""
    import app.agents.underwriting.run as underwriting

    job = Job(kind="underwriting_agents", case_id=DANIEL, status=JobStatus.QUEUED)
    session.add(job)
    await session.commit()
    seen: list[tuple[str | None, float]] = []
    real = underwriting.run_underwriting

    async def watching(*args: Any, **kwargs: Any) -> Any:
        progress = kwargs["progress"]  # the job gave the graph a way to report
        await progress("writing", 0.45)
        async with session_factory() as other:  # what a poll of the job would see right now
            row = await other.get(Job, job.id)
            assert row is not None
            seen.append((row.stage, row.progress))
        return await real(*args, **kwargs)

    monkeypatch.setattr(underwriting, "run_underwriting", watching)
    await stored_assets(session)

    with model_override(writing(GOOD_DRAFT).factory):
        await run_agents_job(session_factory, job.id, None, "underwriting", None, gateway=classic())

    assert seen == [("writing", 0.45)]
    await session.refresh(job)
    assert (job.status, job.stage, job.progress) == (JobStatus.SUCCEEDED, "done", 1.0)
