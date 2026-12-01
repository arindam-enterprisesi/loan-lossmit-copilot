"""The analyses a report is built on, run first when they are missing or out of date.

The agents read stored results only (Feature Design 6.3), so a report is only as good as the
income, credit and asset analyses stored for the case. Before the agents start, the worker calls
``ensure_inputs``: for each analysis the report needs, in the order of ``inputs.underwriting`` in
``config/agents.yaml``, it runs the analysis if there is no successful run of it, or if the newest
one is stale. It runs the same code the analysis endpoints queue (``run_income_job`` and the
others), one after the other, each with its own job row and audit record, so a person sees the same
history as if they had started each analysis themselves. It is code only: no agent, and no model
except the asset analysis's own labeller, which goes through the gateway as it always did.

A run is **stale** when, after it started,

* a document was added, a document was read again or a person corrected a value (all three
  analyses read the documents), or, for the asset analysis, the loan scenario or a labelled
  statement line changed;
* an analysis it builds on (the asset analysis reads income and credit) was run again; or
* the settings it used (``analysis_runs.config_versions``) are no longer the current ones.

If no document has been read yet there is nothing to analyse: the stage reports that as a blocking
gap and runs nothing. It never starts document processing. An analysis that fails does not stop
the others: the report is written without it and the failure is recorded. Nothing here decides
anything about the loan.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.config import InputsSettings
from app.db.enums import AnalysisFeature, AnalysisStatus, JobStatus
from app.db.models import AnalysisRun, Document, ExtractionRun, Job, LoanScenario, Transaction, User
from app.db.models import Field as FieldRow
from app.services import audit
from app.services.analysis_config import AnalysisConfig, get_analysis_config
from app.services.asset_runs import ASSET_JOB_KIND, run_asset_job
from app.services.case_facts import load_case_documents
from app.services.credit_runs import CREDIT_JOB_KIND, run_credit_job
from app.services.income_runs import INCOME_JOB_KIND, run_income_job
from app.settings import get_settings

logger = logging.getLogger(__name__)

ProgressFn = Callable[[str, float], Awaitable[None]]
Runner = Callable[..., Awaitable[None]]

# Each analysis: the job kind it is recorded under and the function the worker runs for it.
RUNNERS: dict[AnalysisFeature, tuple[str, Runner]] = {
    AnalysisFeature.INCOME: (INCOME_JOB_KIND, run_income_job),
    AnalysisFeature.CREDIT: (CREDIT_JOB_KIND, run_credit_job),
    AnalysisFeature.ASSETS: (ASSET_JOB_KIND, run_asset_job),
}
# The analyses an analysis reads the results of.
READS: dict[AnalysisFeature, tuple[AnalysisFeature, ...]] = {
    AnalysisFeature.ASSETS: (AnalysisFeature.INCOME, AnalysisFeature.CREDIT),
}
NO_DOCUMENTS = "No documents have been read for this case yet, so there is nothing to analyse."
# Progress the job shows while the analyses run; the graph's own stages start after it (0.1).
PROGRESS_START, PROGRESS_STEP = 0.03, 0.02


@dataclass
class InputsReport:
    """What the stage did, kept in the report's guardrail results so a person can see it."""

    skipped: bool = False  # auto_run is off, or this report builds on no analyses
    blocked: str | None = None  # why nothing could be run (no document has been read)
    fresh: list[str] = field(default_factory=list)  # analyses that were up to date
    ran: list[dict[str, str]] = field(default_factory=list)  # {"feature", "reason", "status"}

    def record(self) -> dict[str, Any]:
        return {"fresh": self.fresh, "ran": self.ran}


def _now() -> datetime:
    return datetime.now(UTC)


# --- one report at a time per case ------------------------------------------------------------

LOCK_NAMESPACE = 0x4147454E  # "AGEN": keeps these locks apart from any other advisory lock


def case_lock_key(case_id: uuid.UUID) -> int:
    """The case's advisory-lock key: a stable Postgres bigint."""
    return int.from_bytes(case_id.bytes[:8], "big", signed=True) ^ LOCK_NAMESPACE


@asynccontextmanager
async def case_lock(
    factory: async_sessionmaker[AsyncSession], case_id: uuid.UUID
) -> AsyncIterator[None]:
    """Only one job at a time looks at a case's analyses and runs the missing ones.

    Two jobs for the same case (two clicks, two tabs) would each find an analysis missing and run
    it side by side, and the second to write would hit the first's rows. With the lock the second
    waits here, then finds the analyses fresh and runs nothing. It is a Postgres transaction-level
    advisory lock, so it is released when the block ends, however it ends, and a crashed worker
    cannot leave it held (its connection goes and the lock with it)."""
    async with factory() as session:
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": case_lock_key(case_id)}
        )
        try:
            yield
        finally:
            await session.commit()  # ends the transaction, which releases the lock


# --- is an analysis missing or stale? ----------------------------------------------------------


async def _runs(
    session: AsyncSession, case_id: uuid.UUID, feature: AnalysisFeature
) -> tuple[AnalysisRun | None, bool]:
    """The newest successful run of the analysis, and whether one is running right now."""
    newest = await session.scalar(
        sa.select(AnalysisRun)
        .where(
            AnalysisRun.case_id == case_id,
            AnalysisRun.feature == feature,
            AnalysisRun.status == AnalysisStatus.SUCCEEDED,
        )
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    # A run that has been "running" longer than a worker job may take is a crashed one, not a
    # run to wait for.
    cutoff = _now() - timedelta(seconds=get_settings().worker_job_timeout)
    in_flight = await session.scalar(
        sa.select(sa.func.count(AnalysisRun.id)).where(
            AnalysisRun.case_id == case_id,
            AnalysisRun.feature == feature,
            AnalysisRun.status.in_([AnalysisStatus.QUEUED, AnalysisStatus.RUNNING]),
            AnalysisRun.started_at > cutoff,
        )
    )
    return newest, bool(in_flight)


async def _changed_after(
    session: AsyncSession, case_id: uuid.UUID, feature: AnalysisFeature, since: datetime
) -> str | None:
    """What an analysis reads that changed after ``since``, or None."""
    in_case = Document.case_id == case_id
    checks: list[tuple[str, sa.Select[Any]]] = [
        ("a document was added", sa.select(sa.func.max(Document.created_at)).where(in_case)),
        (
            "a document was read again",
            sa.select(sa.func.max(ExtractionRun.created_at))
            .join(Document, Document.id == ExtractionRun.document_id)
            .where(in_case),
        ),
        (
            "a value was corrected",
            sa.select(sa.func.max(FieldRow.reviewed_at))
            .join(Document, Document.id == FieldRow.document_id)
            .where(in_case),
        ),
    ]
    if feature == AnalysisFeature.ASSETS:
        checks += [
            (
                "the loan scenario changed",
                sa.select(sa.func.max(LoanScenario.updated_at)).where(
                    LoanScenario.case_id == case_id
                ),
            ),
            (
                "a statement line was relabelled",
                sa.select(sa.func.max(Transaction.updated_at))
                .join(Document, Document.id == Transaction.document_id)
                .where(in_case),
            ),
        ]
    for what, query in checks:
        latest = await session.scalar(query)
        if latest is not None and latest > since:
            return what
    return None


async def why_run(
    session: AsyncSession,
    case_id: uuid.UUID,
    feature: AnalysisFeature,
    settings: InputsSettings,
    cfg: AnalysisConfig,
) -> tuple[str | None, bool]:
    """Why the analysis must be run now (None: it is up to date), and whether one is already
    running (then another is not started)."""
    newest, in_flight = await _runs(session, case_id, feature)
    if newest is None:
        return "missing", in_flight
    if not settings.stale_after_input_change or newest.started_at is None:
        return None, in_flight
    if (what := await _changed_after(session, case_id, feature, newest.started_at)) is not None:
        return f"stale: {what} after it ran", in_flight
    for upstream in READS.get(feature, ()):
        earlier, _ = await _runs(session, case_id, upstream)
        if earlier is not None and (earlier.started_at or newest.started_at) > newest.started_at:
            return f"stale: the {upstream.value} analysis is newer", in_flight
    if newest.config_versions != AnalysisConfig.snapshot(cfg.uses()):
        return "stale: the analysis settings changed", in_flight
    return None, in_flight


# --- running one ---------------------------------------------------------------------------


async def _request_run(
    factory: async_sessionmaker[AsyncSession],
    feature: AnalysisFeature,
    kind: str,
    case_id: uuid.UUID,
    user_id: uuid.UUID | None,
    reason: str,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Record the request the way ``start_run`` does (job, run, audit), without queueing it: the
    worker is already running, so the analysis is run right here."""
    async with factory() as session:
        job = Job(kind=kind, case_id=case_id, status=JobStatus.QUEUED)
        session.add(job)
        await session.flush()
        run = AnalysisRun(
            case_id=case_id,
            feature=feature,
            status=AnalysisStatus.QUEUED,
            job_id=job.id,
            started_at=_now(),
            created_by=user_id,
        )
        session.add(run)
        await session.flush()
        user = await session.get(User, user_id) if user_id else None
        await audit.record(
            session,
            actor_id=user_id,
            role=user.role.value if user else "worker",
            action=f"{feature.value}.run_requested",
            entity_type="analysis_run",
            entity_id=run.id,
            case_id=case_id,
            after={"job_id": str(job.id), "by": "agents", "reason": reason},
        )
        await session.commit()
        return job.id, run.id


async def _run(
    factory: async_sessionmaker[AsyncSession],
    feature: AnalysisFeature,
    case_id: uuid.UUID,
    user_id: uuid.UUID | None,
    reason: str,
    cfg: AnalysisConfig,
    labeller: Any,
) -> str:
    kind, runner = RUNNERS[feature]
    job_id, run_id = await _request_run(factory, feature, kind, case_id, user_id, reason)
    options: dict[str, Any] = {"config": cfg}
    if feature == AnalysisFeature.ASSETS and labeller is not None:
        options["labeller"] = labeller
    try:
        await runner(factory, job_id, run_id, **options)
    except Exception as exc:  # the analysis jobs record their own failures; this is the rest
        logger.warning(
            "input analysis %s failed case=%s: %s", feature.value, case_id, type(exc).__name__
        )
    async with factory() as session:
        run = await session.get(AnalysisRun, run_id)
        return (
            "succeeded" if run is not None and run.status == AnalysisStatus.SUCCEEDED else "failed"
        )


# --- the stage ---------------------------------------------------------------------------------


def features_for(settings: InputsSettings, kind: str) -> Sequence[AnalysisFeature]:
    return settings.underwriting if kind == "underwriting" else ()


async def ensure_inputs(
    factory: async_sessionmaker[AsyncSession],
    case_id: uuid.UUID,
    user_id: uuid.UUID | None,
    settings: InputsSettings,
    *,
    kind: str = "underwriting",
    progress: ProgressFn | None = None,
    labeller: Any = None,
    analysis_config: AnalysisConfig | None = None,
) -> InputsReport:
    """Run the analyses the report is built on that are missing or stale, in order.

    Never raises for an analysis that fails: it is recorded, and the report is written without
    it. ``progress(stage, fraction)`` is told before each analysis runs."""
    features = features_for(settings, kind)
    report = InputsReport()
    if not settings.auto_run or not features:
        report.skipped = True
        return report
    cfg = analysis_config or get_analysis_config()
    async with case_lock(factory, case_id):
        await _decide_and_run(
            factory, case_id, user_id, settings, features, cfg, report, progress, labeller
        )
    return report


async def _decide_and_run(
    factory: async_sessionmaker[AsyncSession],
    case_id: uuid.UUID,
    user_id: uuid.UUID | None,
    settings: InputsSettings,
    features: Sequence[AnalysisFeature],
    cfg: AnalysisConfig,
    report: InputsReport,
    progress: ProgressFn | None,
    labeller: Any,
) -> None:
    async with factory() as session:
        if not any(d.usable for d in await load_case_documents(session, case_id)):
            report.blocked = NO_DOCUMENTS
            return
    for position, feature in enumerate(features):
        async with factory() as session:
            reason, in_flight = await why_run(session, case_id, feature, settings, cfg)
        if reason is None:
            report.fresh.append(feature.value)
            continue
        if in_flight:
            report.ran.append(
                {"feature": feature.value, "reason": reason, "status": "already running"}
            )
            continue
        if progress is not None:
            try:
                await progress(
                    f"running {feature.value} analysis", PROGRESS_START + PROGRESS_STEP * position
                )
            except Exception as exc:  # a progress report never stops the stage
                logger.warning("progress report failed: %s", type(exc).__name__)
        status = await _run(factory, feature, case_id, user_id, reason, cfg, labeller)
        report.ran.append({"feature": feature.value, "reason": reason, "status": status})
