"""Where each stage of a loss mitigation case stands (research R4, task T018).

This is the one place that computes a stage's input fingerprint: a SHA-256 over the IDs, versions,
statuses and figures the stage reads, never document text. ``case_stage_records`` keeps, for each
time a stage ran, that fingerprint and what happened. Whether a stage is out of date is computed
here when asked, by comparing the stored fingerprint with the one the inputs give now, so nothing
has to remember to set a flag and a change made while a stage was running still shows.

A fingerprint is taken **before** the stage reads its inputs, and the record is appended with that
value. A stage that writes one of its own inputs (the budget's transaction labels) writes it first.

From the budget onwards a stage is also out of date while an earlier stage it rests on has a record
and is not done for its current inputs: a report written again from old research stays out of date,
and rules are not current behind an unfinished confirmation. A person's condition override is not an
input of the rules (it is applied to their result in place and carried forward); it is an input of
the research.

Records are only added (CLAUDE.md rule 6). Nothing here is a model call, an amount or a decision.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.skills import get_skills
from app.agents.config import get_agents_config
from app.db.enums import AnalysisFeature, CaseEventKind, CaseStageOutcome, FlagStatus, PipelineStage
from app.db.models import (
    AnalysisRun,
    Case,
    CaseStageRecord,
    CompletenessResult,
    Document,
    ExtractionRun,
    Flag,
    LoanRecord,
    Report,
    Transaction,
    WaterfallResult,
)
from app.db.models import Field as FieldRow
from app.llm.hardship import HARDSHIP_PROMPT_ID
from app.rag.store import get_rag_store
from app.services import (
    audit,
    budget_runs,
    case_events,
    hardship,
    hardship_runs,
    recommendation_runs,
    reports,
)
from app.services.analysis_config import AnalysisConfig, get_analysis_config
from app.services.lm_pipeline_config import LoadedPipelineConfig, get_pipeline_config
from app.services.waterfall_status import effective_status

StageStatus = Literal[
    "not_started", "running", "done", "out_of_date", "waiting", "blocked", "failed"
]
ActionKind = Literal["start", "confirm", "provide", "rerun", "review", "none"]

STAGES: tuple[PipelineStage, ...] = tuple(PipelineStage)
# The earlier stages each stage rests on: it is not current while one of them is not.
RESTS_ON: dict[PipelineStage, tuple[PipelineStage, ...]] = {
    PipelineStage.BUDGET: (PipelineStage.HARDSHIP_READING,),
    PipelineStage.CONFIRMATION: (PipelineStage.HARDSHIP_READING,),
    PipelineStage.RULES: (
        PipelineStage.HARDSHIP_READING,
        PipelineStage.BUDGET,
        PipelineStage.CONFIRMATION,
    ),
    PipelineStage.RESEARCH: (PipelineStage.RULES,),
    PipelineStage.REPORT: (PipelineStage.RESEARCH, PipelineStage.BUDGET),
}
STAGE_NAMES: dict[PipelineStage, str] = {
    PipelineStage.INTAKE: "Intake",
    PipelineStage.DOCUMENTS: "Documents",
    PipelineStage.HARDSHIP_READING: "Hardship letter reading",
    PipelineStage.BUDGET: "Budget",
    PipelineStage.CONFIRMATION: "Confirmation",
    PipelineStage.RULES: "Rules and lender view",
    PipelineStage.RESEARCH: "Research",
    PipelineStage.REPORT: "Report",
}
# A record that is not done shows as it was recorded.
_AS_RECORDED: dict[CaseStageOutcome, StageStatus] = {
    CaseStageOutcome.DONE: "done",
    CaseStageOutcome.WAITING: "waiting",
    CaseStageOutcome.BLOCKED: "blocked",
    CaseStageOutcome.FAILED: "failed",
}
ITEMS = hardship.ITEMS
MORTGAGE_STATEMENT = "mortgage_statement"


# --- what each stage reads ------------------------------------------------------------------


@dataclass(frozen=True)
class StageSettings:
    """The settings the fingerprints name. Tests pass their own to show a change is seen."""

    pipeline: LoadedPipelineConfig
    analysis: AnalysisConfig


def default_settings() -> StageSettings:
    return StageSettings(get_pipeline_config(), get_analysis_config())


def settings_with(analysis: AnalysisConfig) -> StageSettings:
    """The current settings with a given analysis configuration."""
    return StageSettings(get_pipeline_config(), analysis)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _text(value: object) -> str | None:
    return None if value is None else str(value)


async def _documents(session: AsyncSession, case_id: uuid.UUID) -> list[dict[str, Any]]:
    """Each document: its type and status, its active extraction run, the newest review of one of
    its values, and its open document flags."""
    documents = (
        await session.execute(
            sa.select(Document.id, Document.doc_type, Document.status)
            .where(Document.case_id == case_id)
            .order_by(Document.id)
        )
    ).all()
    ids = [d.id for d in documents]
    runs: dict[uuid.UUID, tuple[uuid.UUID, datetime | None, int]] = {}
    flags: dict[uuid.UUID, list[str]] = {i: [] for i in ids}
    if ids:
        rows = await session.execute(
            sa.select(
                ExtractionRun.document_id,
                ExtractionRun.id,
                sa.func.max(FieldRow.reviewed_at),
                sa.func.coalesce(sa.func.sum(FieldRow.version), 0),
            )
            .outerjoin(FieldRow, FieldRow.run_id == ExtractionRun.id)
            .where(ExtractionRun.document_id.in_(ids), ExtractionRun.active.is_(True))
            .group_by(ExtractionRun.document_id, ExtractionRun.id)
        )
        runs = {row[0]: (row[1], row[2], int(row[3])) for row in rows.all()}
        found = await session.execute(
            sa.select(Flag.entity_id, Flag.code).where(
                Flag.entity_type == "document",
                Flag.entity_id.in_(ids),
                Flag.status == FlagStatus.OPEN,
            )
        )
        for entity_id, code in found.all():
            flags[entity_id].append(code)
    out = []
    for d in documents:
        run = runs.get(d.id)
        out.append(
            {
                "id": str(d.id),
                "type": d.doc_type,
                "status": d.status.value,
                "extraction": str(run[0]) if run else None,
                "reviewed_at": _text(run[1]) if run else None,
                "field_versions": run[2] if run else None,
                "flags": sorted(flags[d.id]),
            }
        )
    return out


async def _loan_record(session: AsyncSession, case_id: uuid.UUID) -> LoanRecord | None:
    return await session.scalar(sa.select(LoanRecord).where(LoanRecord.case_id == case_id))


def _confirmations(view: hardship_runs.HardshipView | None) -> dict[str, Any] | None:
    """The profile and what a person confirmed of it. An unconfirmed reading has no value here."""
    if view is None:
        return None
    confirmed: dict[str, Any] = {}
    for item in ITEMS:
        given = getattr(view.profile, item).get("confirmation")
        confirmed[item] = [given["status"], given["value"], given["at"]] if given else None
    return {"profile": str(view.profile.id), "items": confirmed}


async def _figures(
    session: AsyncSession, view: hardship_runs.HardshipView | None
) -> dict[str, str]:
    """The budget's computed figures, by name."""
    if view is None:
        return {}
    budget = await budget_runs.load_view(session, view.run)
    return {c.name: str(c.value) for c in budget.calculations}


async def _intake(session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings) -> dict[str, Any]:
    record = await _loan_record(session, case_id)
    rules = cfg.pipeline.rule_set_for(record.investor) if record else None
    values = await case_events.current_values(session, case_id)
    request = values.get(CaseEventKind.APPLICATION_RECEIVED)
    return {
        "loan_record": [str(record.id), record.investor] if record else None,
        "rule_set": rules.content_hash if rules else None,
        "request": str(request.id) if request else None,
    }


async def _documents_stage(
    session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings
) -> dict[str, Any]:
    case = await session.get(Case, case_id)
    checklist = cfg.pipeline.config.checklist
    return {
        "documents": await _documents(session, case_id),
        "checklist": cfg.analysis.uses(checklist_id=checklist)[0].as_json(),
        "reference_date": _text(case.reference_date) if case else None,
        # The names completeness matches documents against, as a hash.
        "borrowers": _hash(json.dumps(case.borrower_names)) if case else None,
    }


async def _hardship_reading(
    session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings
) -> dict[str, Any]:
    letter = await hardship_runs.load_letter(session, case_id)
    extraction = None
    if letter is not None:
        extraction = await session.scalar(
            sa.select(ExtractionRun.id).where(
                ExtractionRun.document_id == letter.document_id, ExtractionRun.active.is_(True)
            )
        )
    return {
        "letter": str(letter.document_id) if letter else None,
        "extraction": _text(extraction),
        "prompt": HARDSHIP_PROMPT_ID,
    }


async def _budget(session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings) -> dict[str, Any]:
    view = await hardship_runs.latest(session, case_id)
    adjustments = await budget_runs.carried_adjustments(session, case_id)
    labels = (
        await session.execute(
            sa.select(Transaction.id, Transaction.category, Transaction.updated_at)
            .join(Document, Document.id == Transaction.document_id)
            .where(Document.case_id == case_id)
            .order_by(Transaction.id)
        )
    ).all()
    return {
        "confirmations": _confirmations(view),
        "documents": await _documents(session, case_id),
        "adjustments": [
            [category, str(row.adjusted_amount), _text(row.updated_at)]
            for category, row in sorted(adjustments.items())
        ],
        "labels": _hash(
            json.dumps([[str(r.id), r.category.value, _text(r.updated_at)] for r in labels])
        ),
        "settings": cfg.analysis.snapshot(cfg.analysis.uses()),
    }


async def _confirmation(
    session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings
) -> dict[str, Any]:
    return {"confirmations": _confirmations(await hardship_runs.latest(session, case_id))}


async def _rules(session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings) -> dict[str, Any]:
    record = await _loan_record(session, case_id)
    rules = cfg.pipeline.rule_set_for(record.investor) if record else None
    view = await hardship_runs.latest(session, case_id)
    judgements: dict[str, str | None] = {}
    if view is not None:
        values = hardship.effective_values(view.profile)
        for item in ("duration", "intent"):
            value, confirmed = values[item]
            judgements[item] = value if confirmed else None
    figures = await _figures(session, view)
    wanted = ["documented_gross_monthly_income"]
    if rules is not None:
        wanted.append(f"surplus_{rules.config.settings.surplus_basis.value}")
    gathered = (
        await recommendation_runs.gather_inputs(session, case_id, rules.config) if rules else None
    )
    statement = {}
    if gathered is not None:
        for name in ("arrears", "contractual_payment", "unpaid_balance", "months_delinquent"):
            fact = getattr(gathered, name)
            statement[name] = str(fact.value) if fact else None
    return {
        "profile": str(view.profile.id) if view else None,
        "judgements": judgements,
        "figures": {name: figures.get(name) for name in wanted},
        "statement": statement,
        "loan_record": [
            str(record.id),
            record.investor,
            record.months_delinquent,
            str(record.arrears_amount),
            str(record.monthly_payment),
            str(record.unpaid_balance),
        ]
        if record
        else None,
        "rule_set": rules.content_hash if rules else None,
    }


async def _research(
    session: AsyncSession, case_id: uuid.UUID, cfg: StageSettings
) -> dict[str, Any]:
    rules_run = await session.scalar(
        sa.select(AnalysisRun.id)
        .where(
            AnalysisRun.case_id == case_id, AnalysisRun.feature == AnalysisFeature.LM_RECOMMENDATION
        )
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    conditions: dict[str, str] = {}
    if rules_run is not None:
        rows = await session.execute(
            sa.select(WaterfallResult.conditions).where(WaterfallResult.run_id == rules_run)
        )
        conditions = {c["id"]: effective_status(c) for group in rows.scalars() for c in group}
    completeness = (
        await session.execute(
            sa.select(AnalysisRun.id, CompletenessResult.items)
            .join(CompletenessResult, CompletenessResult.run_id == AnalysisRun.id)
            .where(
                AnalysisRun.case_id == case_id,
                AnalysisRun.feature == AnalysisFeature.COMPLETENESS,
            )
            .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
            .limit(1)
        )
    ).first()
    return {
        "rules_run": _text(rules_run),
        "conditions": dict(sorted(conditions.items())),
        "completeness": [
            str(completeness[0]),
            [
                [i["item_id"], i["status"], (i.get("override") or {}).get("at")]
                for i in completeness[1]
            ],
        ]
        if completeness
        else None,
        "sources": sorted([s.id, s.version] for s in get_rag_store().source_info()),
        "agents": get_agents_config().version,
        # What the agents are given: the skills' text and the pipeline settings (topics, labels).
        "skills": get_skills().content_hash,
        "pipeline": cfg.pipeline.content_hash,
    }


async def stage_inputs(
    session: AsyncSession,
    case_id: uuid.UUID,
    stage: PipelineStage,
    settings: StageSettings | None = None,
) -> dict[str, Any]:
    """What the stage reads, as plain data: IDs, versions, statuses and figures."""
    cfg = settings or default_settings()
    if stage is PipelineStage.REPORT:
        research = await fingerprint(session, case_id, PipelineStage.RESEARCH, cfg)
        return await _report_inputs(session, case_id, research)
    readers = {
        PipelineStage.INTAKE: _intake,
        PipelineStage.DOCUMENTS: _documents_stage,
        PipelineStage.HARDSHIP_READING: _hardship_reading,
        PipelineStage.BUDGET: _budget,
        PipelineStage.CONFIRMATION: _confirmation,
        PipelineStage.RULES: _rules,
        PipelineStage.RESEARCH: _research,
    }
    return await readers[stage](session, case_id, cfg)


def _digest(stage: PipelineStage, inputs: dict[str, Any]) -> str:
    return _hash(json.dumps([stage.value, inputs], sort_keys=True, separators=(",", ":")))


async def _report_inputs(
    session: AsyncSession, case_id: uuid.UUID, research_fingerprint: str
) -> dict[str, Any]:
    view = await hardship_runs.latest(session, case_id)
    return {
        "research": research_fingerprint,
        "confirmations": _confirmations(view),
        "figures": await _figures(session, view),
    }


async def report_fingerprint(
    session: AsyncSession, case_id: uuid.UUID, research_fingerprint: str
) -> str:
    """The report's fingerprint when it is written from the research with that fingerprint."""
    return _digest(
        PipelineStage.REPORT, await _report_inputs(session, case_id, research_fingerprint)
    )


async def fingerprint(
    session: AsyncSession,
    case_id: uuid.UUID,
    stage: PipelineStage,
    settings: StageSettings | None = None,
) -> str:
    """The SHA-256 of what the stage would read now."""
    await session.flush()
    return _digest(stage, await stage_inputs(session, case_id, stage, settings))


# --- records --------------------------------------------------------------------------------


def _output(record: CaseStageRecord) -> dict[str, str] | None:
    if record.output_run_id is not None:
        return {"type": "analysis_run", "id": str(record.output_run_id)}
    found = record.detail.get("output")
    return dict(found) if found else None


async def newest_record(
    session: AsyncSession, case_id: uuid.UUID, stage: PipelineStage
) -> CaseStageRecord | None:
    return await session.scalar(
        sa.select(CaseStageRecord)
        .where(CaseStageRecord.case_id == case_id, CaseStageRecord.stage == stage)
        .order_by(CaseStageRecord.seq.desc())
        .limit(1)
    )


async def newest_records(
    session: AsyncSession, case_id: uuid.UUID
) -> dict[PipelineStage, CaseStageRecord]:
    rows = (
        await session.execute(
            sa.select(CaseStageRecord)
            .where(CaseStageRecord.case_id == case_id)
            .order_by(CaseStageRecord.seq)
        )
    ).scalars()
    return {row.stage: row for row in rows}  # the last one of a stage wins


async def append_record(
    session: AsyncSession,
    case_id: uuid.UUID,
    stage: PipelineStage,
    outcome: CaseStageOutcome,
    input_fingerprint: str,
    *,
    pipeline_run_id: uuid.UUID | None = None,
    output_run_id: uuid.UUID | None = None,
    output: tuple[str, uuid.UUID] | None = None,
    reason: str | None = None,
    detail: dict[str, Any] | None = None,
    created_by: uuid.UUID | None = None,
) -> CaseStageRecord:
    """Add what a stage did, with its audit event (``lm.stage_<stage>``). ``output`` names an
    output that is not an analysis run as (type, ID). ``reason`` and ``detail`` hold fixed wording
    and IDs, never document text. The caller commits."""
    data = dict(detail or {})
    if reason:
        data["reason"] = reason
    if output is not None:
        data["output"] = {"type": output[0], "id": str(output[1])}
    record = CaseStageRecord(
        case_id=case_id,
        stage=stage,
        outcome=outcome,
        input_fingerprint=input_fingerprint,
        pipeline_run_id=pipeline_run_id,
        output_run_id=output_run_id,
        detail=data,
        created_by=created_by,
    )
    session.add(record)
    await session.flush()
    await audit.record(
        session,
        actor_id=None,
        role="worker",
        action=f"lm.stage_{stage.value}",
        entity_type="case_stage_record",
        entity_id=record.id,
        case_id=case_id,
        after={
            "outcome": outcome.value,
            "output": _output(record),
            "pipeline_run_id": str(pipeline_run_id) if pipeline_run_id else None,
            "reason": reason,
        },
    )
    return record


# --- is a report still current? -------------------------------------------------------------


async def report_is_out_of_date(
    session: AsyncSession, report: Report, settings: StageSettings | None = None
) -> bool:
    """Whether a loss mitigation report was written before something it rests on changed. A report
    with a stage record is compared with it. One without (a seeded sample, or one written before
    records) is out of date once there is a newer evaluation or a later condition override."""
    record = await session.scalar(
        sa.select(CaseStageRecord)
        .where(
            CaseStageRecord.case_id == report.case_id,
            CaseStageRecord.stage == PipelineStage.REPORT,
            CaseStageRecord.outcome == CaseStageOutcome.DONE,
            CaseStageRecord.detail[("output", "id")].astext == str(report.id),
        )
        .order_by(CaseStageRecord.seq.desc())
        .limit(1)
    )
    if record is None:
        newest = await reports.latest_waterfall_run(session, report.case_id)
        if newest is None or newest.id != report.run_id:
            return True
        later = await session.scalar(
            sa.select(sa.func.count(WaterfallResult.id)).where(
                WaterfallResult.run_id == report.run_id,
                WaterfallResult.overridden_at > report.created_at,
            )
        )
        return bool(later)
    cfg = settings or default_settings()
    if record.input_fingerprint != await fingerprint(
        session, report.case_id, PipelineStage.REPORT, cfg
    ):
        return True
    states = await load_states(session, report.case_id, settings=cfg)
    research = next(s for s in states if s.stage is PipelineStage.RESEARCH)
    return research.record is not None and research.status != "done"


# --- where the case stands ------------------------------------------------------------------


@dataclass(frozen=True)
class StageState:
    stage: PipelineStage
    status: StageStatus
    reason: str | None
    output: dict[str, str] | None
    finished_at: datetime | None
    record: CaseStageRecord | None


@dataclass(frozen=True)
class NextAction:
    kind: ActionKind
    message: str


async def _confirmed_since(session: AsyncSession, case_id: uuid.UUID) -> bool:
    """Whether every judgement a waiting confirmation asked for has been given."""
    view = await hardship_runs.latest(session, case_id)
    return view is not None and all(
        confirmed for _, confirmed in hardship.effective_values(view.profile).values()
    )


async def load_states(
    session: AsyncSession,
    case_id: uuid.UUID,
    *,
    running: PipelineStage | None = None,
    settings: StageSettings | None = None,
) -> list[StageState]:
    """Every stage in order with its status now. ``running`` is the stage an active job is on."""
    cfg = settings or default_settings()
    records = await newest_records(session, case_id)
    found: dict[PipelineStage, StageStatus] = {}
    states: list[StageState] = []
    for stage in STAGES:
        record = records.get(stage)
        status: StageStatus
        if record is None:
            status = "not_started"
        elif record.outcome is CaseStageOutcome.WAITING and await _confirmed_since(
            session, case_id
        ):
            status = "out_of_date"  # nothing is waited for any more: the pass has to be carried on
        elif record.outcome is not CaseStageOutcome.DONE:
            status = _AS_RECORDED[record.outcome]
        elif record.input_fingerprint != await fingerprint(session, case_id, stage, cfg) or any(
            earlier in records and found[earlier] != "done" for earlier in RESTS_ON.get(stage, ())
        ):
            status = "out_of_date"
        else:
            status = "done"
        found[stage] = status
        states.append(
            StageState(
                stage=stage,
                status="running" if stage is running else status,
                reason=record.detail.get("reason") if record else None,
                output=_output(record) if record else None,
                finished_at=record.created_at if record else None,
                record=record,
            )
        )
    return states


_SECOND_REVIEW = {
    "awaiting_second": "A second reviewer must read the report and record their review.",
    "returned": "The second reviewer returned the report. Deal with the reason and record your "
    "review again.",
}


def next_action(
    states: Sequence[StageState],
    *,
    job_active: bool = False,
    report_signed_off: bool = False,
    timing_notes: Sequence[str] = (),
    review_state: str | None = None,
) -> NextAction:
    """The next thing to happen: what the first stage that is not done needs, followed by the
    compliance clock's alerts and held steps (``timing_runs.notes``)."""
    found = _next_action(states, job_active=job_active, report_signed_off=report_signed_off)
    if found.kind == "review" and review_state in _SECOND_REVIEW:
        found = NextAction("review", _SECOND_REVIEW[review_state])
    return NextAction(found.kind, " ".join([found.message, *timing_notes]))


def _next_action(
    states: Sequence[StageState], *, job_active: bool, report_signed_off: bool
) -> NextAction:
    if job_active:
        return NextAction("none", "The pipeline is running.")
    first = next((s for s in states if s.status != "done"), None)
    if first is None:
        if report_signed_off:
            return NextAction("none", "Nothing is waiting on you.")
        return NextAction("review", "Read the report and record your review.")
    name = STAGE_NAMES[first.stage]
    if first.status == "running":
        return NextAction("none", "The pipeline is running.")
    if first.status == "waiting":
        return NextAction(
            "confirm", "Confirm or correct the hardship reason, onset, duration and intent."
        )
    if first.status == "blocked":
        return NextAction("provide", first.reason or f"{name} needs something from you.")
    if first.status == "failed":
        return NextAction("rerun", f"{name} did not finish. Start the pipeline to try again.")
    if first.status == "out_of_date":
        return NextAction("rerun", f"{name} is out of date. Start the pipeline to run it again.")
    return NextAction("start", "Start the pipeline.")
