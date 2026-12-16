"""The loss mitigation pipeline from start to report (spec 002, user story 1; task T015).

The worker is run for real against Postgres: the case graph, its checkpoints, the stage services
and the report graph. Only the models are fakes, and every call to them is counted, so a test can
show that a resumed pass repeats nothing and that no rule used a judgement nobody confirmed.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import jobs
from app.db.enums import (
    AnalysisFeature,
    AnalysisStatus,
    CaseStageOutcome,
    DocumentStatus,
    JobStatus,
    PipelineStage,
    ReportKind,
)
from app.db.models import (
    AuditEvent,
    Calculation,
    CaseStageRecord,
    CompletenessResult,
    Document,
    Job,
    LenderView,
    LoanRecord,
)
from app.services import case_pipeline, case_stages, hardship_runs, report_writer
from tests.db.conftest import FakeQueue
from tests.db.lm_pipeline_helpers import (
    ALL_ITEMS,
    ANGELA,
    SPECIALIST_ID,
    BadQuoteReader,
    Fakes,
    angela_case,
    confirm,
    count,
    reason,
    reports,
    run_pass,
    runs,
    start,
    statuses,
    to_the_end,
    waterfall,
    work,
)

BLOCKED = re.compile(r"\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b", re.I)
BEFORE_THE_PAUSE = ("intake", "documents", "hardship_reading", "budget")
AFTER_THE_PAUSE = ("rules", "research", "report")


async def recorded(session: AsyncSession, stage: PipelineStage) -> list[CaseStageOutcome]:
    rows = await session.execute(
        sa.select(CaseStageRecord.outcome)
        .where(CaseStageRecord.case_id == ANGELA, CaseStageRecord.stage == stage)
        .order_by(CaseStageRecord.seq)
    )
    return list(rows.scalars())


# --- up to the pause -----------------------------------------------------------------------------


async def test_the_first_pass_runs_what_code_can_and_stops_at_the_pause(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    fakes = Fakes()
    queue = FakeQueue()

    job = await start(session, queue)
    assert (job.kind, job.status) == ("lm_pipeline", JobStatus.QUEUED)
    assert [c[0] for c in queue.calls] == ["run_lm_pipeline"]
    await work(session_factory, job.id, fakes)

    await session.refresh(job)
    assert (job.status, job.stage, job.error) == (JobStatus.SUCCEEDED, "confirmation", None)
    found = await statuses(session)
    assert {found[s] for s in BEFORE_THE_PAUSE} == {"done"}
    assert found["confirmation"] == "waiting"
    assert {found[s] for s in AFTER_THE_PAUSE} == {"not_started"}
    [run] = await runs(session, AnalysisFeature.LM_PIPELINE)
    assert run.status == AnalysisStatus.RUNNING  # the pass stays open at the pause
    assert (await case_pipeline.paused_pass(session, ANGELA)) is not None
    assert {"pipeline_settings", "rule_set"} <= set(run.config_versions)
    # The letter was read once, the statements labelled, and no report model was asked anything.
    assert (fakes.reader.calls, fakes.labeller.calls > 0, fakes.model.requests) == (1, True, [])
    states = await case_stages.load_states(session, ANGELA)
    assert case_stages.next_action(states).kind == "confirm"


async def test_no_rule_is_applied_while_a_judgement_is_unconfirmed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    fakes = Fakes()
    await run_pass(session, session_factory, fakes)

    await confirm(session, ("primary_reason", "onset", "intent"))  # not the duration
    job = await run_pass(session, session_factory, fakes)

    assert (job.status, job.stage) == (JobStatus.SUCCEEDED, "confirmation")
    assert (await statuses(session))["confirmation"] == "waiting"
    assert await runs(session, AnalysisFeature.LM_RECOMMENDATION) == []
    assert len(await runs(session, AnalysisFeature.LM_PIPELINE)) == 1
    assert fakes.model.requests == []


async def test_a_quote_that_fails_verification_shows_at_the_pause(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    await run_pass(session, session_factory, Fakes(reader=BadQuoteReader()))

    view = await hardship_runs.latest(session, ANGELA)
    assert view is not None
    assert view.profile.primary_reason["verified"] is False
    assert view.flags
    assert (await statuses(session))["confirmation"] == "waiting"


# --- after the pause -----------------------------------------------------------------------------


async def test_confirming_all_four_resumes_without_repeating_a_stage(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    first = Fakes()
    await run_pass(session, session_factory, first)
    await confirm(session)

    second = Fakes()  # a restarted worker: nothing is carried over but the database
    job = await run_pass(session, session_factory, second)

    assert (job.status, job.stage, job.progress) == (JobStatus.SUCCEEDED, "done", 1.0)
    assert (second.reader.calls, second.labeller.calls) == (0, 0)
    assert second.model.requests  # the report agents ran now, after the rules
    [run] = await runs(session, AnalysisFeature.LM_PIPELINE)
    assert run.status == AnalysisStatus.SUCCEEDED and run.finished_at is not None
    for stage in (PipelineStage.INTAKE, PipelineStage.DOCUMENTS, PipelineStage.HARDSHIP_READING):
        assert await recorded(session, stage) == [CaseStageOutcome.DONE]
    assert len(await runs(session, AnalysisFeature.COMPLETENESS)) == 1
    assert len(await runs(session, AnalysisFeature.LM_RECOMMENDATION)) == 1
    assert set((await statuses(session)).values()) == {"done"}
    states = await case_stages.load_states(session, ANGELA)
    assert case_stages.next_action(states).kind == "review"


async def test_angelas_rules_and_lender_view(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())

    assert {r.option.value: r.status.value for r in await waterfall(session)} == {
        "repayment_plan": "not_met",
        "forbearance": "not_met",
        "payment_deferral": "not_met",
        "loan_modification": "met",
        "short_sale": "not_reached",
        "deed_in_lieu": "not_reached",
    }
    newest = (await runs(session, AnalysisFeature.LM_RECOMMENDATION))[-1]
    view = await session.scalar(sa.select(LenderView).where(LenderView.run_id == newest.id))
    assert view is not None
    assert (view.foreclosure_loss, view.modification_cost, view.advantage) == (
        Decimal("16310.00"),
        Decimal("13893.00"),
        Decimal("2417.00"),
    )
    calculations = {
        c.name: c
        for c in (
            await session.execute(sa.select(Calculation).where(Calculation.run_id == newest.id))
        ).scalars()
    }
    assert calculations["target_payment"].value == Decimal("1470.00")
    assert calculations["modification_advantage"].working == "16,310.00 - 13,893.00 = 2,417.00"
    [report] = [r for r in await reports(session) if r.run_id == newest.id]
    assert report.kind == ReportKind.LM_RECOMMENDATION
    assert not BLOCKED.search(json.dumps(report.sections))


async def test_a_pass_audits_every_stage_and_the_labelling_without_document_text(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())

    events = (
        (
            await session.execute(
                sa.select(AuditEvent).where(
                    AuditEvent.case_id == ANGELA, AuditEvent.action.like("lm.%")
                )
            )
        )
        .scalars()
        .all()
    )
    actions = {e.action for e in events}
    assert {f"lm.stage_{s.value}" for s in PipelineStage} <= actions
    assert "lm.budget_labelled" in actions
    text = json.dumps([[e.action, e.before, e.after] for e in events], default=str).lower()
    assert "cut my hours" not in text and "whitfield" not in text


# --- stopping and carrying on --------------------------------------------------------------------


async def test_a_failed_report_stage_resumes_without_repeating_finished_steps(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await angela_case(session)
    await run_pass(session, session_factory, Fakes())
    await confirm(session)

    write = report_writer.write_report

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(report_writer, "write_report", broken)
    failing = Fakes()
    job = await run_pass(session, session_factory, failing)

    assert (job.status, job.stage) == (JobStatus.FAILED, "report")
    assert job.error == "The report could not be written."
    assert (await statuses(session))["report"] == "failed"
    assert failing.model.requests  # the research and the draft were made, and are checkpointed

    monkeypatch.setattr(report_writer, "write_report", write)
    again = Fakes()
    job = await run_pass(session, session_factory, again)

    assert job.status == JobStatus.SUCCEEDED, job.error
    assert again.calls == (0, 0, 0)  # only the unfinished last step ran
    assert (await statuses(session))["report"] == "done"
    assert len(await runs(session, AnalysisFeature.LM_RECOMMENDATION)) == 1
    assert len(await recorded(session, PipelineStage.RULES)) == 1


async def test_a_second_start_returns_the_running_job(session: AsyncSession) -> None:
    await angela_case(session)
    queue = FakeQueue()
    first = await start(session, queue)
    second = await start(session, queue)
    assert second.id == first.id and len(queue.calls) == 1
    assert await count(session, Job, kind=jobs.PIPELINE_JOB_KIND) == 1


async def test_a_start_while_paused_resumes_that_pass(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    fakes = Fakes()
    await run_pass(session, session_factory, fakes)
    before = await count(session, CaseStageRecord)

    job = await run_pass(session, session_factory, fakes)

    assert (job.status, job.stage) == (JobStatus.SUCCEEDED, "confirmation")
    assert len(await runs(session, AnalysisFeature.LM_PIPELINE)) == 1
    assert await count(session, CaseStageRecord) == before
    assert fakes.reader.calls == 1


async def test_a_job_delivered_twice_does_not_repeat_the_pass(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    fakes = Fakes()
    await to_the_end(session, session_factory, fakes)
    job = (
        (
            await session.execute(
                sa.select(Job)
                .where(Job.kind == jobs.PIPELINE_JOB_KIND)
                .order_by(Job.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    assert job is not None
    calls, records = fakes.calls, await count(session, CaseStageRecord)

    await work(session_factory, job.id, fakes)

    assert (fakes.calls, await count(session, CaseStageRecord)) == (calls, records)


# --- what ends a pass ----------------------------------------------------------------------------


async def test_documents_still_being_processed_end_the_pass_blocked(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    stub = await session.scalar(
        sa.select(Document).where(Document.case_id == ANGELA, Document.doc_type == "pay_stub")
    )
    assert stub is not None
    stub.status = DocumentStatus.PROCESSING
    await session.commit()
    fakes = Fakes()

    job = await run_pass(session, session_factory, fakes)

    assert (job.status, job.stage) == (JobStatus.FAILED, "documents")
    assert job.error == case_pipeline.STILL_PROCESSING
    found = await statuses(session)
    assert (found["documents"], found["hardship_reading"]) == ("blocked", "not_started")
    [run] = await runs(session, AnalysisFeature.LM_PIPELINE)
    assert run.status == AnalysisStatus.FAILED
    assert fakes.calls == (0, 0, 0)


@pytest.mark.parametrize(
    ("missing", "stage", "says"),
    [
        ("loan_record", PipelineStage.INTAKE, "no loan record"),
        ("investor", PipelineStage.INTAKE, "No rule set is configured"),
        ("letter", PipelineStage.HARDSHIP_READING, "No hardship letter"),
        ("borrower_names", PipelineStage.DOCUMENTS, "borrower names"),
        ("reference_date", PipelineStage.DOCUMENTS, "reference date"),
    ],
)
async def test_something_missing_ends_the_pass_blocked_with_the_reason(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    missing: str,
    stage: PipelineStage,
    says: str,
) -> None:
    letter = await angela_case(session, loan_record=missing != "loan_record")
    if missing == "investor":
        await session.execute(
            sa.update(LoanRecord).where(LoanRecord.case_id == ANGELA).values(investor="Nobody")
        )
    elif missing == "letter":
        await session.execute(
            sa.update(Document).where(Document.id == letter).values(doc_type=None)
        )
    elif missing == "borrower_names":
        await session.execute(
            sa.text("UPDATE cases SET borrower_names = '[]' WHERE id = :i"), {"i": ANGELA}
        )
    elif missing == "reference_date":
        await session.execute(
            sa.text("UPDATE cases SET reference_date = NULL WHERE id = :i"), {"i": ANGELA}
        )
    await session.commit()
    session.expire_all()
    fakes = Fakes()

    job = await run_pass(session, session_factory, fakes)

    assert (job.status, job.stage) == (JobStatus.FAILED, stage.value)
    assert job.error is not None and says in job.error
    assert (await statuses(session))[stage.value] == "blocked"
    assert says in (await reason(session, stage) or "")
    assert await runs(session, AnalysisFeature.LM_RECOMMENDATION) == []
    assert fakes.model.requests == []


async def test_a_pass_after_the_missing_thing_is_added_runs_on(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session, profile=False)
    await run_pass(session, session_factory, Fakes())
    await session.execute(
        sa.text(
            "UPDATE cases SET borrower_names = '[\"Angela Whitfield\"]', "
            "reference_date = '2026-10-16' "
            "WHERE id = :i"
        ),
        {"i": ANGELA},
    )
    await session.commit()
    session.expire_all()

    job = await run_pass(session, session_factory, Fakes())

    assert (job.status, job.stage) == (JobStatus.SUCCEEDED, "confirmation")
    assert len(await runs(session, AnalysisFeature.LM_PIPELINE)) == 2
    assert await recorded(session, PipelineStage.INTAKE) == [CaseStageOutcome.DONE]


async def test_incomplete_but_readable_documents_continue(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    await session.execute(
        sa.update(Document)
        .where(Document.case_id == ANGELA, Document.doc_type == "pay_stub")
        .values(doc_type=None)
    )
    await session.commit()

    job = await to_the_end(session, session_factory, Fakes())

    assert job.status == JobStatus.SUCCEEDED, job.error
    conditions = {c["id"]: c["status"] for r in await waterfall(session) for c in r.conditions}
    assert conditions["loan_modification.target_payment"] == "not_evaluable"
    completeness = (await runs(session, AnalysisFeature.COMPLETENESS))[-1]
    items = await session.scalar(
        sa.select(CompletenessResult.items).where(CompletenessResult.run_id == completeness.id)
    )
    assert items is not None
    assert any(i["status"] != "satisfied" and "pay" in i["item_id"] for i in items)


async def test_the_system_confirms_nothing(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await angela_case(session)
    await run_pass(session, session_factory, Fakes())
    view = await hardship_runs.latest(session, ANGELA)
    assert view is not None and view.profile.confirmed_at is None
    assert all("confirmation" not in getattr(view.profile, item) for item in ALL_ITEMS)
    assert await count(session, AuditEvent, action="hardship.confirmed") == 0


async def test_the_worker_function_runs_a_queued_pass(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    from app.worker import WorkerSettings, run_lm_pipeline

    await angela_case(session)
    job = await start(session)
    fakes = Fakes()
    context = {"session_factory": session_factory, "hardship_reader": fakes.reader}
    context |= {"labeller": fakes.labeller}

    await run_lm_pipeline(context, str(job.id), str(SPECIALIST_ID))

    await session.refresh(job)
    assert run_lm_pipeline in WorkerSettings.functions
    assert (job.status, job.stage) == (JobStatus.SUCCEEDED, "confirmation")
