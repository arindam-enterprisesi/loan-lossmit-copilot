"""Running the agents in the worker: start a job from the API, run it, record the outcome.

    POST /cases/{id}/underwriting-report                          -> kind "underwriting"
    POST /cases/{id}/underwriting-report/latest/agents/{a}/rerun  -> kind "underwriting", agent a
    POST /cases/{id}/lm-recommendation/latest/agents/{a}/rerun    -> kind "lm", agent a
    POST /cases/{id}/lm-pipeline                                  -> kind "lm_pipeline"
    POST /cases/{id}/drafts (and a section's regenerate)         -> kind "lm_draft_<type>"

A pipeline pass (``loss_mitigation.pipeline``) is an analysis run of its own. At the
confirmation pause its job ends and the pass stays open; the next job for the case resumes it.

The LM agents also run straight after the rules in ``run_recommendation_job``
(``run_lm_after_rules``). A failed agent never fails the job: the report completes with the
section marked "not available" (Feature Design 6.5). Only an error outside the agents does.

The job row follows the graph: each step tells it its stage and progress (``_job_progress``), which
is what the frontend polls. The job itself writes the final "done".
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.config import get_agents_config
from app.agents.prerequisites import ensure_inputs
from app.agents.scores import draft_scores, from_reasons
from app.db.enums import (
    AgentName,
    AnalysisFeature,
    AnalysisStatus,
    DraftType,
    JobStatus,
    PipelineStage,
)
from app.db.models import AnalysisRun, Draft, Job
from app.evaluation import judge
from app.llm import tracing
from app.llm.gateway import Gateway
from app.llm.models import is_overridden
from app.llm.routing import routing_args, routing_audit
from app.rag.store import RagStore
from app.services import audit, case_pipeline, drafts, hardship, hardship_runs, report_writer
from app.services.analysis_config import AnalysisConfig
from app.services.case_lock import case_lock, lock_case, lock_drafts
from app.services.documents import UploadFailedError
from app.services.lm_pipeline_config import LoadedPipelineConfig
from app.services.pipeline import cause_chain
from app.services.queue import DRAFT_FUNCTION, PIPELINE_FUNCTION, JobQueue
from app.services.security import CurrentUser
from app.services.transaction_labels import TransactionLabeller
from app.settings import get_settings

logger = logging.getLogger(__name__)

AGENTS_FUNCTION = "run_agents"
Kind = Literal["underwriting", "lm", "personal_loan"]
FAILED_MESSAGE = "The agents could not be run."
PIPELINE_JOB_KIND = "lm_pipeline"
PIPELINE_FAILED = "The pipeline could not be run."
DRAFT_FAILED = "The draft could not be written."
SECTION_FAILED = "The section could not be written. The draft is unchanged."
BEING_WRITTEN = "This draft is being written. Try again when it has finished."
FINISHED = (JobStatus.SUCCEEDED, JobStatus.FAILED)


class NothingToRerunError(LookupError):
    """There is no run (or no waterfall) whose agent could be re-run."""


async def _active_job(session: AsyncSession, case_id: uuid.UUID, job_kind: str) -> Job | None:
    """The case's job of this kind that is queued or running, if any. A job that has reported no
    progress for ``jobs.active_window_seconds`` is a lost one (the worker stopped) and does not
    count, so a crashed worker never blocks a case for long."""
    window = get_agents_config().jobs.active_window_seconds
    cutoff = datetime.now(UTC) - timedelta(seconds=window)
    return await session.scalar(
        sa.select(Job)
        .where(
            Job.case_id == case_id,
            Job.kind == job_kind,
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            Job.updated_at > cutoff,
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )


async def start_agents(
    session: AsyncSession,
    queue: JobQueue,
    user: CurrentUser,
    case_id: uuid.UUID,
    kind: Kind,
    agent: AgentName | None = None,
    *,
    use_model_routing: bool | None = None,
) -> Job:
    """Record the request and queue it. Commits, because the job is queued only after the rows."""
    if agent is not None:
        await _target_run(session, case_id, kind)  # 404 before anything is queued
    if (active := await _active_job(session, case_id, f"{kind}_agents")) is not None:
        return active  # a report is already being written: show that one, never start a second
    job = Job(kind=f"{kind}_agents", case_id=case_id, status=JobStatus.QUEUED)
    session.add(job)
    await session.flush()
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action=f"{kind}.agents_requested",
        entity_type="job",
        entity_id=job.id,
        case_id=case_id,
        after={"agent": agent.value if agent else "all", **routing_audit(use_model_routing)},
    )
    await session.commit()
    return await _enqueue(
        session,
        queue,
        job,
        AGENTS_FUNCTION,
        user.id,
        kind,
        agent.value if agent else None,
        *routing_args(use_model_routing),
    )


async def _enqueue(
    session: AsyncSession, queue: JobQueue, job: Job, function: str, *args: str | None
) -> Job:
    """Queue a job that is already committed; one that cannot be queued is marked failed."""
    try:
        await queue.enqueue(function, str(job.id), *args, job_id=str(job.id))
    except Exception as exc:
        logger.warning("queueing job %s failed: %s", job.id, type(exc).__name__)
        job.status, job.error = JobStatus.FAILED, "The request was saved but could not be queued."
        await session.commit()
        raise UploadFailedError(
            "queue_unavailable", "The request was saved but could not be queued. Please try again."
        ) from exc
    await session.refresh(job)
    return job


async def _target_run(session: AsyncSession, case_id: uuid.UUID, kind: Kind) -> AnalysisRun:
    if kind == "underwriting":
        from app.agents.underwriting.run import latest_underwriting_run

        run = await latest_underwriting_run(session, case_id)
    else:
        from app.services.reports import latest_waterfall_run

        run = await latest_waterfall_run(session, case_id)
    if run is None:
        raise NothingToRerunError(kind)
    return run


def _job_progress(
    factory: async_sessionmaker[AsyncSession], job_id: uuid.UUID
) -> Callable[[str, float], Awaitable[None]]:
    """Tell the job row which step the graph is on, in a transaction of its own so a person polling
    ``GET /jobs/{id}`` sees it while the run's own transaction is still open."""

    async def report(stage: str, progress: float) -> None:
        async with factory() as session:
            job = await session.get(Job, job_id)
            if job is not None:
                job.stage, job.progress = stage, progress
                await session.commit()

    return report


async def run_agents_job(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    user_id: uuid.UUID | None,
    kind: Kind,
    agent: str | None,
    **deps: Any,
) -> None:
    """What the worker runs. ``deps`` (gateway, store, config, labeller) are for tests.

    A new underwriting report first runs the analyses it is built on that are missing or stale
    (``ensure_inputs``). If no document has been read yet there is nothing to analyse, and the job
    fails with that reason instead of writing an empty report."""
    from app.agents.loss_mitigation.run import run_lm_agents
    from app.agents.personal_banking.run import run_pl_underwriting
    from app.agents.underwriting.run import run_underwriting

    rerun = AgentName(agent) if agent else None
    async with factory() as session:
        job = await session.get(Job, job_id)
        if job is None or job.case_id is None:
            raise LookupError(f"agents job {job_id} does not exist")
        case_id = job.case_id
        job.status, job.stage, job.progress = JobStatus.RUNNING, "agents", 0.02
        job.attempts += 1
        await session.commit()
        deps.setdefault("progress", _job_progress(factory, job_id))
        config = deps.setdefault("config", get_agents_config())
        labeller, analysis_config = deps.pop("labeller", None), deps.pop("analysis_config", None)
        try:
            inputs = None
            if kind == "underwriting" and rerun is None:  # a re-run reuses what is stored
                ran = await ensure_inputs(
                    factory,
                    case_id,
                    user_id,
                    config.inputs,
                    kind=kind,
                    progress=deps["progress"],
                    labeller=labeller,
                    analysis_config=analysis_config,
                )
                if ran.blocked:
                    job.status, job.stage, job.error = JobStatus.FAILED, "inputs", ran.blocked
                    await session.commit()
                    return
                inputs = None if ran.skipped else ran.record()
            if kind == "personal_loan":
                report = await run_pl_underwriting(session, case_id, user_id=user_id, **deps)
            elif kind == "underwriting":
                run = await _target_run(session, case_id, kind) if rerun else None
                report = await run_underwriting(
                    session, case_id, user_id=user_id, run=run, rerun=rerun, inputs=inputs, **deps
                )
            else:
                run = await _target_run(session, case_id, kind)
                report = await run_lm_agents(session, run, rerun=rerun, **deps)
            job.status, job.stage, job.progress, job.error = JobStatus.SUCCEEDED, "done", 1.0, None
            await audit.record(
                session,
                actor_id=None,
                role="worker",
                action=f"{kind}.report_written",
                entity_type="report",
                entity_id=report.id,
                case_id=case_id,
                after={"version": report.version, "agent": agent or "all"},
            )
            await session.commit()
            if kind == "personal_loan":  # after the commit: it grades what was saved
                await judge.judge_live(session, report)
        except Exception as exc:
            await session.rollback()
            logger.warning("agents job failed job=%s: %s", job_id, type(exc).__name__)
            failed = await session.get(Job, job_id)
            if failed is not None:
                failed.status, failed.error = JobStatus.FAILED, FAILED_MESSAGE
                await session.commit()


async def run_lm_after_rules(session: AsyncSession, run: AnalysisRun, **deps: Any) -> str:
    """The LM agents on a fresh waterfall run. Skipped without a model (``PIPELINE_LLM=fake``);
    a failure is logged and leaves the waterfall as it is."""
    if not deps and get_settings().pipeline_llm == "fake" and not is_overridden():
        return "skipped"
    from app.agents.loss_mitigation.run import run_lm_agents

    try:
        await run_lm_agents(session, run, **deps)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.warning("LM agents failed run=%s: %s", run.id, type(exc).__name__)
        return "failed"
    return "written"


# --- case communications ---------------------------------------------------------------------


def draft_job_kind(draft_type: DraftType) -> str:
    return f"lm_draft_{draft_type.value}"


async def active_draft_job(session: AsyncSession, draft: Draft) -> Job | None:
    return await _active_job(session, draft.case_id, draft_job_kind(draft.type))


async def hold_for_person(session: AsyncSession, draft: Draft) -> None:
    """Take the drafts' lock before a person's change. Raises while the drafter is writing this
    draft: what a person changed now could be lost from the version it writes."""
    await lock_drafts(session, draft.case_id)
    if await active_draft_job(session, draft) is not None:
        raise drafts.DraftConflictError(BEING_WRITTEN)


async def latest_draft_job(session: AsyncSession, draft: Draft) -> tuple[Job | None, bool]:
    """The newest job that wrote this draft, and whether it is queued or running."""
    if (active := await active_draft_job(session, draft)) is not None:
        return active, True
    newest = await session.scalar(
        sa.select(Job)
        .where(Job.case_id == draft.case_id, Job.kind == draft_job_kind(draft.type))
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )
    return newest, False


async def start_draft(
    session: AsyncSession,
    queue: JobQueue,
    user: CurrentUser,
    case_id: uuid.UUID,
    draft_type: DraftType,
) -> tuple[Job, Draft]:
    """Draft this communication, or draft it again. While it is being written a second request is
    answered with the same job. Commits."""
    draft = await drafts.open_draft(session, case_id, draft_type, user)  # takes the drafts' lock
    if (active := await active_draft_job(session, draft)) is not None:
        await session.commit()
        return active, draft
    return await _queue_draft(session, queue, user, draft, None), draft


async def start_regeneration(
    session: AsyncSession, queue: JobQueue, user: CurrentUser, draft: Draft, section_id: str
) -> Job:
    """Have the drafter write one free section again. Commits."""
    drafts.free_section(draft.type, section_id)
    await hold_for_person(session, draft)
    if await drafts.latest_version(session, draft.id) is None:
        raise drafts.DraftConflictError("There is no version to change yet. Draft it again.")
    return await _queue_draft(session, queue, user, draft, section_id)


async def _queue_draft(
    session: AsyncSession,
    queue: JobQueue,
    user: CurrentUser,
    draft: Draft,
    section_id: str | None,
) -> Job:
    job = Job(
        kind=draft_job_kind(draft.type),
        case_id=draft.case_id,
        status=JobStatus.QUEUED,
        created_at=datetime.now(UTC),  # not now(): the newest writing is found by this
    )
    session.add(job)
    await session.flush()
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action="lm.draft_requested",
        entity_type="draft",
        entity_id=draft.id,
        case_id=draft.case_id,
        after={"type": draft.type.value, "section": section_id},
    )
    await session.commit()
    return await _enqueue(session, queue, job, DRAFT_FUNCTION, user.id, str(draft.id), section_id)


async def run_draft_job(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    user_id: uuid.UUID | None,
    draft_id: uuid.UUID,
    section_id: str | None,
    *,
    gateway: Gateway | None = None,
) -> None:
    async with factory() as session:
        job = await session.get(Job, job_id)
        if job is None or job.status in FINISHED:
            return
        job.status, job.stage, job.progress = JobStatus.RUNNING, "drafting", 0.1
        job.attempts += 1
        await session.commit()
        error: str | None = None
        with tracing.work_span("work.draft", metadata={"draft_id": str(draft_id)}) as work:
            try:
                version = await drafts.generate(
                    session, draft_id, user_id=user_id, section_id=section_id, gateway=gateway
                )
                work.score(draft_scores(version.check_results))
            except drafts.DrafterFailedError:
                error = SECTION_FAILED
            except Exception as exc:
                logger.warning("draft job failed job=%s: %s", job_id, type(exc).__name__)
                error = DRAFT_FAILED
            if error:
                work.score(from_reasons([], failed=True))
        await session.rollback()
        finished = await session.get(Job, job_id, populate_existing=True)
        if finished is None:
            return
        if error is None:
            finished.status, finished.stage, finished.progress = JobStatus.SUCCEEDED, "done", 1.0
            finished.error = None
        else:
            finished.status, finished.error = JobStatus.FAILED, error
        await session.commit()


# --- the loss mitigation pipeline ------------------------------------------------------------


async def start_pipeline(
    session: AsyncSession,
    queue: JobQueue,
    user: CurrentUser,
    case_id: uuid.UUID,
    *,
    action: str = "lm.pipeline_requested",
    use_model_routing: bool | None = None,
) -> Job:
    """Start the case's pipeline, or continue it. One job is queued or running for a case at a
    time: a second request is answered with that job. Commits."""
    await lock_case(session, case_id)  # two requests at once must not both queue; commit releases
    if (active := await _active_job(session, case_id, PIPELINE_JOB_KIND)) is not None:
        await session.commit()
        return active
    job = Job(kind=PIPELINE_JOB_KIND, case_id=case_id, status=JobStatus.QUEUED)
    session.add(job)
    await session.flush()
    await audit.record(
        session,
        actor_id=uuid.UUID(user.id),
        role=user.role.value,
        action=action,
        entity_type="job",
        entity_id=job.id,
        case_id=case_id,
        after=routing_audit(use_model_routing) or None,
    )
    await session.commit()
    return await _enqueue(
        session, queue, job, PIPELINE_FUNCTION, user.id, *routing_args(use_model_routing)
    )


async def latest_pipeline_job(session: AsyncSession, case_id: uuid.UUID) -> tuple[Job | None, bool]:
    """The case's newest pipeline job, and whether it is queued or running (not a lost one)."""
    active = await _active_job(session, case_id, PIPELINE_JOB_KIND)
    if active is not None:
        return active, True
    newest = await session.scalar(
        sa.select(Job)
        .where(Job.case_id == case_id, Job.kind == PIPELINE_JOB_KIND)
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )
    return newest, False


async def queue_resume(
    session: AsyncSession, queue: JobQueue, user: CurrentUser, case_id: uuid.UUID
) -> Job:
    """Queue the job that resumes the case's paused pass, once a person has confirmed."""
    return await start_pipeline(
        session, queue, user, case_id, action="lm.pipeline_resume_requested"
    )


async def _pass_for(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    case_id: uuid.UUID,
    user_id: uuid.UUID | None,
    pipeline: LoadedPipelineConfig | None,
) -> uuid.UUID:
    """The pass this job works on: the paused one, the job's own (delivered again), or a new one."""
    async with factory() as session:
        run = await case_pipeline.paused_pass(session, case_id) or await session.scalar(
            sa.select(AnalysisRun).where(
                AnalysisRun.job_id == job_id, AnalysisRun.feature == AnalysisFeature.LM_PIPELINE
            )
        )
        if run is None:
            # A pass still marked running here was left by a worker that stopped: its finished
            # stages are recorded, so the new pass does not repeat them.
            await session.execute(
                sa.update(AnalysisRun)
                .where(
                    AnalysisRun.case_id == case_id,
                    AnalysisRun.feature == AnalysisFeature.LM_PIPELINE,
                    AnalysisRun.status == AnalysisStatus.RUNNING,
                )
                .values(status=AnalysisStatus.FAILED, finished_at=datetime.now(UTC))
            )
            run = await report_writer.start_run(
                session,
                case_id,
                AnalysisFeature.LM_PIPELINE,
                created_by=user_id,
                job_id=job_id,
            )
            await case_pipeline.record_pass_settings(session, run, pipeline)
        run.job_id = job_id
        await session.commit()
        return run.id


async def _stay_paused(
    factory: async_sessionmaker[AsyncSession], job_id: uuid.UUID, case_id: uuid.UUID
) -> bool:
    """End the job at the pause, unless the last judgement was confirmed while the pass was
    stopping. Decided under the case lock, which a resume request also takes, so a confirmation
    is never lost between the two."""
    async with case_lock(factory, case_id), factory() as session:
        view = await hardship_runs.latest(session, case_id)
        if view is not None and case_pipeline.all_confirmed(view):
            return False
        job = await session.get(Job, job_id)
        assert job is not None
        job.status, job.error = JobStatus.SUCCEEDED, None
        job.stage, job.progress = PipelineStage.CONFIRMATION.value, 0.5
        await session.commit()
    return True


async def _close_pass(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    pass_id: uuid.UUID | None,
    ended: str | None,
    error: str | None,
) -> None:
    """Record how the job and its pass ended. ``error`` None means every stage is done."""
    async with factory() as session:
        job = await session.get(Job, job_id)
        if job is not None:
            job.status = JobStatus.FAILED if error else JobStatus.SUCCEEDED
            job.stage, job.error = ended or job.stage, error
            if error is None:
                job.stage, job.progress = "done", 1.0
        run = await session.get(AnalysisRun, pass_id) if pass_id else None
        if run is not None:
            status = AnalysisStatus.FAILED if error else AnalysisStatus.SUCCEEDED
            await report_writer.finish_run(session, run, status)
            await audit.record(
                session,
                actor_id=None,
                role="worker",
                action="lm.pipeline_ended",
                entity_type="analysis_run",
                entity_id=run.id,
                case_id=run.case_id,
                after={"status": status.value, "stage": ended, "reason": error},
            )
        await session.commit()


async def run_pipeline_job_lm(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    user_id: uuid.UUID | None,
    *,
    reader: hardship.HardshipReader | None = None,
    labeller: TransactionLabeller | None = None,
    store: RagStore | None = None,
    analysis_config: AnalysisConfig | None = None,
    pipeline: LoadedPipelineConfig | None = None,
) -> None:
    """What the worker runs: the case's pass, until it pauses for a person or ends. The keyword
    arguments are for tests."""
    from app.agents.loss_mitigation.pipeline import CaseContext, run_case_graph

    async with factory() as session:
        job = await session.get(Job, job_id)
        if job is None or job.case_id is None:
            raise LookupError(f"pipeline job {job_id} does not exist")
        if job.status in FINISHED:
            return  # delivered again after it ended
        case_id = job.case_id
        job.status, job.stage, job.progress = JobStatus.RUNNING, PipelineStage.INTAKE.value, 0.02
        job.attempts += 1
        await session.commit()
    pass_id: uuid.UUID | None = None
    try:
        deps = case_pipeline.PipelineDeps(factory, user_id, reader, labeller)
        deps.analysis = analysis_config or deps.analysis
        deps.pipeline = pipeline or deps.pipeline
        pass_id = await _pass_for(factory, job_id, case_id, user_id, deps.pipeline)
        context = CaseContext(
            case_id,
            pass_id,
            deps,
            store=store,
            progress=_job_progress(factory, job_id),
        )
        while True:
            outcome = await run_case_graph(context)
            if not outcome.paused:
                break
            if await _stay_paused(factory, job_id, case_id):
                return
        await _close_pass(factory, job_id, pass_id, outcome.ended, outcome.reason)
    except Exception as exc:
        logger.warning("pipeline job failed job=%s: %s", job_id, cause_chain(exc))
        await _close_pass(factory, job_id, pass_id, None, PIPELINE_FAILED)
