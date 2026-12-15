"""The loss mitigation stages that need no agent, and their recalculation (research R5, R6).

Each stage has one runner. A runner does nothing when the stage's newest record is done for the
inputs as they are now, so running a pass again, or running a node of the case graph twice, is
safe. It takes the fingerprint before it reads its inputs, commits its own work and appends a record
(``case_stages.append_record``, which audits it). A stage that cannot run because something is
missing is recorded ``blocked`` with what is missing; one that raises is recorded ``failed``.

Stages that are plain code run under the case's advisory lock, one stage at a time. No lock is held
across a model call (the letter reading and the labelling of statement lines).

``refresh_code_stages`` is what a person's change calls: it recalculates the code-only stages whose
inputs changed, never calls a model, and leaves alone anything that rests on a reading, a labelling
or a confirmation that is not current. Research and report are the agents' and live in
``app.agents.loss_mitigation.pipeline``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import (
    AnalysisFeature,
    AnalysisStatus,
    CaseStageOutcome,
    DocumentStatus,
    HardshipSource,
    Pillar,
    PipelineStage,
)
from app.db.models import AnalysisRun, Case, Document, LoanRecord
from app.llm.tasks import LABEL_PROMPT_ID
from app.services import (
    audit,
    case_stages,
    completeness_runs,
    hardship,
    hardship_runs,
    recommendation_runs,
    timing_runs,
)
from app.services.analysis_config import AnalysisConfig, get_analysis_config
from app.services.asset_runs import sync_transactions, unlabelled_lines
from app.services.case_facts import load_case_documents
from app.services.case_lock import case_lock
from app.services.config_versions import record_config_versions
from app.services.lm_pipeline_config import LoadedPipelineConfig, get_pipeline_config
from app.services.pipeline import cause_chain
from app.services.transaction_labels import TransactionLabeller, get_labeller

logger = logging.getLogger(__name__)

NO_PROFILE = "Enter the borrower names and the reference date on the case profile first."
STILL_PROCESSING = "Documents are still being processed."
NO_DOCUMENTS = "No document has been read for this case yet."
NO_LETTER = "No hardship letter has been read for this case yet."
NO_READING = "The hardship letter has not been read yet."
CONFIRM = "Confirm or correct the hardship reason, onset, duration and intent."
FAILED: dict[PipelineStage, str] = {
    PipelineStage.INTAKE: "The loan record could not be read.",
    PipelineStage.DOCUMENTS: "The documents could not be checked.",
    PipelineStage.HARDSHIP_READING: "The hardship letter could not be read.",
    PipelineStage.BUDGET: "The budget could not be completed.",
    PipelineStage.CONFIRMATION: "The confirmations could not be checked.",
    PipelineStage.RULES: "The rules could not be applied to this case.",
}
_WAITING_TO_BE_READ = (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING)


@dataclass
class PipelineDeps:
    """What the runners need. ``reader`` and ``labeller`` default to the process's own."""

    factory: async_sessionmaker[AsyncSession]
    user_id: uuid.UUID | None = None
    reader: hardship.HardshipReader | None = None
    labeller: TransactionLabeller | None = None
    analysis: AnalysisConfig = field(default_factory=get_analysis_config)
    pipeline: LoadedPipelineConfig = field(default_factory=get_pipeline_config)

    @property
    def settings(self) -> case_stages.StageSettings:
        return case_stages.StageSettings(self.pipeline, self.analysis)


@dataclass(frozen=True)
class StageResult:
    stage: PipelineStage
    outcome: CaseStageOutcome
    reason: str | None = None
    ran: bool = False  # False: it was current already


async def record_pass_settings(
    session: AsyncSession, run: AnalysisRun, pipeline: LoadedPipelineConfig | None = None
) -> None:
    """Record on a pass the pipeline settings and, if the case's investor has one, the rule set."""
    pipeline = pipeline or get_pipeline_config()
    uses = [pipeline.use()]
    versions: dict[str, Any] = {uses[0].kind: uses[0].as_json()}
    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == run.case_id))
    rules = pipeline.rule_set_for(record.investor) if record else None
    if rules is not None:
        uses.append(rules.use())
        versions |= rules.snapshot()
    await record_config_versions(session, uses)
    run.config_versions = {**run.config_versions, **versions}


# --- recording ------------------------------------------------------------------------------


async def _record(
    session: AsyncSession,
    case_id: uuid.UUID,
    stage: PipelineStage,
    outcome: CaseStageOutcome,
    fingerprint: str,
    pipeline_run_id: uuid.UUID | None,
    *,
    output_run_id: uuid.UUID | None = None,
    output: tuple[str, uuid.UUID] | None = None,
    reason: str | None = None,
) -> None:
    """Append a record, unless it would only repeat the stage's newest one (a node run twice)."""
    newest = await case_stages.newest_record(session, case_id, stage)
    if (
        newest is not None
        and newest.outcome is outcome
        and outcome is not CaseStageOutcome.DONE
        and newest.input_fingerprint == fingerprint
        and newest.pipeline_run_id == pipeline_run_id
        and newest.detail.get("reason") == reason
    ):
        return
    await case_stages.append_record(
        session,
        case_id,
        stage,
        outcome,
        fingerprint,
        pipeline_run_id=pipeline_run_id,
        output_run_id=output_run_id,
        output=output,
        reason=reason,
    )


async def _is_current(
    session: AsyncSession, case_id: uuid.UUID, stage: PipelineStage, fingerprint: str
) -> bool:
    record = await case_stages.newest_record(session, case_id, stage)
    if (
        record is None
        or record.outcome is not CaseStageOutcome.DONE
        or record.input_fingerprint != fingerprint
    ):
        return False
    if stage is PipelineStage.HARDSHIP_READING:
        # The newest profile must still be that reading: a seeded sample is not one.
        view = await hardship_runs.latest(session, case_id)
        return (
            view is not None
            and view.profile.source is HardshipSource.MODEL
            and view.run.id == record.output_run_id
        )
    return True


# --- the stages -----------------------------------------------------------------------------


async def _intake(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    stage = PipelineStage.INTAKE
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    if await _is_current(session, case_id, stage, fingerprint):
        return StageResult(stage, CaseStageOutcome.DONE)
    record = await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))
    reason = None
    if record is None:
        reason = "This case has no loan record. Add it before starting."
    elif deps.pipeline.rule_set_for(record.investor) is None:
        reason = f"No rule set is configured for the investor {record.investor}."
    if reason is not None:
        await _record(
            session, case_id, stage, CaseStageOutcome.BLOCKED, fingerprint, pass_id, reason=reason
        )
        return StageResult(stage, CaseStageOutcome.BLOCKED, reason, ran=True)
    assert record is not None
    await _record(
        session,
        case_id,
        stage,
        CaseStageOutcome.DONE,
        fingerprint,
        pass_id,
        output=("loan_record", record.id),
    )
    return StageResult(stage, CaseStageOutcome.DONE, ran=True)


async def _being_read(session: AsyncSession, case_id: uuid.UUID) -> bool:
    """Whether a document of the case is still waiting to be read or being read."""
    waiting = await session.scalar(
        sa.select(sa.func.count(Document.id)).where(
            Document.case_id == case_id, Document.status.in_(_WAITING_TO_BE_READ)
        )
    )
    return bool(waiting)


async def _documents_blocker(session: AsyncSession, case: Case) -> str | None:
    if not case.borrower_names or case.reference_date is None:
        return NO_PROFILE
    if await _being_read(session, case.id):
        return STILL_PROCESSING
    if not any(d.usable for d in await load_case_documents(session, case.id)):
        return NO_DOCUMENTS
    return None


async def _documents(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    stage = PipelineStage.DOCUMENTS
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    if await _is_current(session, case_id, stage, fingerprint):
        return StageResult(stage, CaseStageOutcome.DONE)
    case = await session.get(Case, case_id)
    assert case is not None
    reason = await _documents_blocker(session, case)
    if reason is not None:
        await _record(
            session, case_id, stage, CaseStageOutcome.BLOCKED, fingerprint, pass_id, reason=reason
        )
        return StageResult(stage, CaseStageOutcome.BLOCKED, reason, ran=True)
    view = await completeness_runs.run_completeness(
        session, None, case, deps.pipeline.config.checklist, deps.analysis
    )
    await _record(
        session,
        case_id,
        stage,
        CaseStageOutcome.DONE,
        fingerprint,
        pass_id,
        output_run_id=view.run.id,
    )
    return StageResult(stage, CaseStageOutcome.DONE, ran=True)


async def _hardship_reading(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    stage = PipelineStage.HARDSHIP_READING
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    if await _is_current(session, case_id, stage, fingerprint):
        return StageResult(stage, CaseStageOutcome.DONE)
    if await hardship_runs.load_letter(session, case_id) is None:
        await _record(
            session,
            case_id,
            stage,
            CaseStageOutcome.BLOCKED,
            fingerprint,
            pass_id,
            reason=NO_LETTER,
        )
        return StageResult(stage, CaseStageOutcome.BLOCKED, NO_LETTER, ran=True)
    await hardship.read_letter(session, case_id, deps.user_id, deps.reader, pipeline_run_id=pass_id)
    return StageResult(stage, CaseStageOutcome.DONE, ran=True)


async def _label_new_lines(deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID) -> None:
    """Label the statement lines nobody has labelled: the budget's only model call."""
    documents = await load_case_documents(session, case_id)
    if not await unlabelled_lines(session, documents):
        return
    case = await session.get(Case, case_id)
    assert case is not None
    labelled = await sync_transactions(session, deps.labeller or get_labeller(), case, documents)
    await audit.record(
        session,
        actor_id=None,
        role="worker",
        action="lm.budget_labelled",
        entity_type="case",
        entity_id=case_id,
        case_id=case_id,
        after={"lines": labelled, "prompt_id": LABEL_PROMPT_ID},
    )
    await session.commit()


async def _budget(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    stage = PipelineStage.BUDGET
    view = await hardship_runs.latest(session, case_id)
    if view is None:
        fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
        await _record(
            session,
            case_id,
            stage,
            CaseStageOutcome.BLOCKED,
            fingerprint,
            pass_id,
            reason=NO_READING,
        )
        return StageResult(stage, CaseStageOutcome.BLOCKED, NO_READING, ran=True)
    await _label_new_lines(deps, session, case_id)
    await session.commit()  # nothing of this session's is open while the lock is taken
    async with case_lock(deps.factory, case_id):
        fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
        ran = not await _is_current(session, case_id, stage, fingerprint)
        if ran:
            await hardship.build_budget(
                session,
                view.run,
                None,
                deps.analysis,
                pipeline_run_id=pass_id,
                user_id=deps.user_id,
            )
        await session.commit()  # before the lock is released
    return StageResult(stage, CaseStageOutcome.DONE, ran=ran)


async def _confirmation(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    """Whether a person has confirmed all four judgements of the newest reading. The system never
    confirms one itself."""
    stage = PipelineStage.CONFIRMATION
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    view = await hardship_runs.latest(session, case_id)
    if view is None or not all_confirmed(view):
        await _record(
            session, case_id, stage, CaseStageOutcome.WAITING, fingerprint, pass_id, reason=CONFIRM
        )
        return StageResult(stage, CaseStageOutcome.WAITING, CONFIRM, ran=True)
    if await _is_current(session, case_id, stage, fingerprint):
        return StageResult(stage, CaseStageOutcome.DONE)
    await _record(
        session,
        case_id,
        stage,
        CaseStageOutcome.DONE,
        fingerprint,
        pass_id,
        output=("hardship_profile", view.profile.id),
    )
    return StageResult(stage, CaseStageOutcome.DONE, ran=True)


def all_confirmed(view: hardship_runs.HardshipView) -> bool:
    return all(confirmed for _, confirmed in hardship.effective_values(view.profile).values())


async def _rules(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, pass_id: uuid.UUID | None
) -> StageResult:
    stage = PipelineStage.RULES
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    if await _is_current(session, case_id, stage, fingerprint):
        return StageResult(stage, CaseStageOutcome.DONE)
    try:
        rule_set = await recommendation_runs.rule_set_for_case(session, case_id, deps.pipeline)
    except recommendation_runs.RuleSetError as exc:
        await _record(
            session,
            case_id,
            stage,
            CaseStageOutcome.BLOCKED,
            fingerprint,
            pass_id,
            reason=exc.message,
        )
        return StageResult(stage, CaseStageOutcome.BLOCKED, exc.message, ran=True)
    run = await recommendation_runs.run_recommendation_rules(
        session, case_id, user_id=deps.user_id, rule_set=rule_set
    )
    await _record(
        session, case_id, stage, CaseStageOutcome.DONE, fingerprint, pass_id, output_run_id=run.id
    )
    return StageResult(stage, CaseStageOutcome.DONE, ran=True)


Runner = Callable[[PipelineDeps, AsyncSession, uuid.UUID, uuid.UUID | None], Awaitable[StageResult]]
RUNNERS: dict[PipelineStage, Runner] = {
    PipelineStage.INTAKE: _intake,
    PipelineStage.DOCUMENTS: _documents,
    PipelineStage.HARDSHIP_READING: _hardship_reading,
    PipelineStage.BUDGET: _budget,
    PipelineStage.CONFIRMATION: _confirmation,
    PipelineStage.RULES: _rules,
}
# Plain code from start to end, so they run under the case lock. The budget locks its own
# arithmetic after labelling, and the reading is a model call.
_LOCKED = (
    PipelineStage.INTAKE,
    PipelineStage.DOCUMENTS,
    PipelineStage.CONFIRMATION,
    PipelineStage.RULES,
)


async def run_stage(
    deps: PipelineDeps,
    case_id: uuid.UUID,
    stage: PipelineStage,
    pipeline_run_id: uuid.UUID | None,
) -> StageResult:
    """Bring one stage up to date and commit. Never raises for a failure inside the stage: it is
    recorded ``failed`` and returned."""
    runner = RUNNERS[stage]
    try:
        if stage in _LOCKED:
            async with case_lock(deps.factory, case_id), deps.factory() as session:
                result = await runner(deps, session, case_id, pipeline_run_id)
                await session.commit()
        else:
            async with deps.factory() as session:
                result = await runner(deps, session, case_id, pipeline_run_id)
                await session.commit()
        return result
    except Exception as exc:
        logger.warning("stage %s failed case=%s: %s", stage.value, case_id, cause_chain(exc))
    async with deps.factory() as session:
        fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
        await _record(
            session,
            case_id,
            stage,
            CaseStageOutcome.FAILED,
            fingerprint,
            pipeline_run_id,
            reason=FAILED[stage],
        )
        await session.commit()
    return StageResult(stage, CaseStageOutcome.FAILED, FAILED[stage], ran=True)


# --- recalculating after a person's change --------------------------------------------------


async def has_pipeline_run(session: AsyncSession, case_id: uuid.UUID) -> bool:
    return (
        await session.scalar(
            sa.select(AnalysisRun.id)
            .where(
                AnalysisRun.case_id == case_id, AnalysisRun.feature == AnalysisFeature.LM_PIPELINE
            )
            .limit(1)
        )
    ) is not None


async def _changed(deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID) -> None:
    """Recalculate each code-only stage whose inputs changed, in order, one lock at a time."""
    for stage in (
        PipelineStage.INTAKE,
        PipelineStage.DOCUMENTS,
        PipelineStage.BUDGET,
        PipelineStage.CONFIRMATION,
        PipelineStage.RULES,
    ):
        await session.commit()  # nothing of this session's is open while the lock is taken
        try:
            async with case_lock(deps.factory, case_id):
                if await _recalculable(deps, session, case_id, stage):
                    if stage is PipelineStage.BUDGET:
                        view = await hardship_runs.latest(session, case_id)
                        assert view is not None
                        await hardship.build_budget(session, view.run, None, deps.analysis)
                    else:
                        await RUNNERS[stage](deps, session, case_id, None)
                await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.warning(
                "recalculating %s failed case=%s: %s", stage.value, case_id, cause_chain(exc)
            )


async def _recalculable(
    deps: PipelineDeps, session: AsyncSession, case_id: uuid.UUID, stage: PipelineStage
) -> bool:
    """Whether the stage ran before, its inputs changed, and code alone can bring it up to date."""
    record = await case_stages.newest_record(session, case_id, stage)
    if record is None:
        return False
    fingerprint = await case_stages.fingerprint(session, case_id, stage, deps.settings)
    if record.input_fingerprint == fingerprint:
        return False
    if stage is PipelineStage.INTAKE:
        return True
    if stage is PipelineStage.DOCUMENTS:
        case = await session.get(Case, case_id)
        assert case is not None
        return await _documents_blocker(session, case) is None
    states = {
        s.stage: s.status
        for s in await case_stages.load_states(session, case_id, settings=deps.settings)
    }
    if states[PipelineStage.HARDSHIP_READING] != "done":
        return False
    view = await hardship_runs.latest(session, case_id)
    if view is None:
        return False
    if stage is PipelineStage.BUDGET:
        # A document still being read is half an input; a new statement line must be labelled
        # first, and that is a model call. Either way the budget shows as out of date.
        if await _being_read(session, case_id):
            return False
        return not await unlabelled_lines(session, await load_case_documents(session, case_id))
    if stage is PipelineStage.CONFIRMATION:
        return all_confirmed(view)
    return states[PipelineStage.BUDGET] == "done" and states[PipelineStage.CONFIRMATION] == "done"


async def paused_pass(session: AsyncSession, case_id: uuid.UUID) -> AnalysisRun | None:
    """The case's pipeline pass that is waiting for a person's confirmations, if there is one."""
    run = await session.scalar(
        sa.select(AnalysisRun)
        .where(AnalysisRun.case_id == case_id, AnalysisRun.feature == AnalysisFeature.LM_PIPELINE)
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    if run is None or run.status != AnalysisStatus.RUNNING:
        return None
    record = await case_stages.newest_record(session, case_id, PipelineStage.CONFIRMATION)
    if (
        record is None
        or record.pipeline_run_id != run.id
        or record.outcome is not CaseStageOutcome.WAITING
    ):
        return None
    return run


async def refresh_code_stages(session: AsyncSession, case_id: uuid.UUID) -> None:
    """After a person's change (a document read, a value reviewed, a type set, an override, an
    adjustment, a confirmation): recalculate what code alone can, for a loss mitigation case that
    has had a pipeline pass. Call it once the change is made; it commits the session first, so the
    change is stored, then works in a session of its own. It calls no model, and a failure is
    logged and never reaches the person's action."""
    await session.commit()
    try:
        options: dict[str, Any] = {
            "bind": session.bind,
            "expire_on_commit": False,
            "join_transaction_mode": "create_savepoint",
            "info": dict(session.sync_session.info),  # the same tenant
        }
        factory = async_sessionmaker(**options)
        async with factory() as own:
            case = await own.get(Case, case_id)
            if case is None or case.pillar is not Pillar.LOSS_MITIGATION:
                return
            await timing_runs.refresh(own, case_id)  # the compliance clock needs no pass
            await own.commit()
            if not await has_pipeline_run(own, case_id):
                return
            await _changed(PipelineDeps(factory), own, case_id)
    except Exception as exc:
        logger.warning("recalculation failed case=%s: %s", case_id, cause_chain(exc))
