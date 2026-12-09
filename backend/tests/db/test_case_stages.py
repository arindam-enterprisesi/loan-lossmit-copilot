"""Stage fingerprints and statuses of the loss mitigation pipeline (research R4, task T014).

A stage record holds a hash of the inputs a stage read. Whether a stage is out of date is computed
from that hash when asked, never stored, so no change to a case can leave an old result looking
current. These tests build Angela Whitfield's case as the reader leaves it and change one input at a
time.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.demo.loan_record import seed_loan_record
from app.db.enums import (
    CaseEventKind,
    CaseStageOutcome,
    HardshipSource,
    PipelineStage,
    Role,
    WaterfallStatus,
)
from app.db.models import AnalysisRun, Case, Document, ExtractionRun, LoanRecord, Transaction
from app.db.seed import case_id, seed
from app.db.seed import user_id as seed_user_id
from app.services import (
    budget_runs,
    case_events,
    case_stages,
    completeness_runs,
    hardship,
    hardship_runs,
    recommendation_runs,
    review,
    review_conditions,
    timing_runs,
)
from app.services.analysis_config import get_analysis_config
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.security import CurrentUser
from app.services.transaction_labels import FakeLabeller
from tests.db.test_hardship_budget_api import DATA, StubReader, seed_documents

ANGELA = case_id("Angela Whitfield — hardship")
SPECIALIST = CurrentUser(
    id=str(seed_user_id("lm_specialist")), name="Demo Specialist", role=Role.LOSS_MITIGATION
)
STAGES = tuple(PipelineStage)
ALL_ITEMS = ("primary_reason", "onset", "duration", "intent")
# Words from Angela's documents: none of them may be part of what a fingerprint is built from.
DOCUMENT_TEXT = re.compile(r"whitfield|angela|cut my hours|groceries|gross monthly income", re.I)


@pytest.fixture(autouse=True)
async def angela(session: AsyncSession) -> None:
    """Angela with her documents read, her letter read, her budget built and a loan record."""
    await seed(session, "demo-pass")
    case = await session.get(Case, ANGELA)
    assert case is not None
    case.borrower_names = ["Angela Whitfield"]
    case.reference_date = date.fromisoformat(DATA["borrower"]["reference_date"])
    await seed_loan_record(session, ANGELA, DATA["loan_record"])
    await seed_documents(session)
    letter = await hardship_runs.load_letter(session, ANGELA)
    assert letter is not None
    reading = await StubReader().read(letter.lines, application_reasons=[])
    profile = await hardship_runs.store_profile(
        session,
        case_id=ANGELA,
        document_id=letter.document_id,
        profile=reading.profile,
        checks=reading.checks,
        config=hardship_runs.get_hardship_config(),
        source=HardshipSource.MODEL,
        created_by=None,
    )
    run = await session.get(AnalysisRun, profile.run_id)
    assert run is not None
    await budget_runs.compute_for_run(session, run, labeller=FakeLabeller())
    await session.commit()


async def fingerprints(session: AsyncSession) -> dict[PipelineStage, str]:
    return {s: await case_stages.fingerprint(session, ANGELA, s) for s in STAGES}


def changed(
    before: dict[PipelineStage, str], after: dict[PipelineStage, str]
) -> set[PipelineStage]:
    return {s for s in STAGES if before[s] != after[s]}


async def confirm(session: AsyncSession, *items: str, **values: str) -> None:
    given = {
        item: hardship.ItemConfirmation(
            values.get(item), "Checked with the borrower" if item in values else None
        )
        for item in items
    }
    await hardship.confirm_items(session, SPECIALIST, ANGELA, given)


async def correct_field(session: AsyncSession, doc_type: str, name: str, value: str) -> None:
    document = await session.scalar(
        sa.select(Document).where(Document.case_id == ANGELA, Document.doc_type == doc_type)
    )
    assert document is not None
    found = await review.field_in_active_run(session, document.id, name)
    assert found is not None
    await review.review_field(
        session,
        SPECIALIST,
        document,
        name,
        action="correct",
        expected_version=found[1].version,
        value=value,
        reason="Misread",
    )
    await session.commit()


async def record_all_done(session: AsyncSession) -> None:
    for stage in STAGES:
        await case_stages.append_record(
            session,
            ANGELA,
            stage,
            CaseStageOutcome.DONE,
            await case_stages.fingerprint(session, ANGELA, stage),
        )
    await session.commit()


async def statuses(session: AsyncSession, **kwargs: object) -> dict[str, str]:
    states = await case_stages.load_states(session, ANGELA, **kwargs)  # type: ignore[arg-type]
    return {state.stage.value: state.status for state in states}


# --- fingerprints -------------------------------------------------------------------------------


async def test_fingerprints_are_stable_sha256(session: AsyncSession) -> None:
    first = await fingerprints(session)
    assert first == await fingerprints(session)
    assert all(re.fullmatch(r"[0-9a-f]{64}", value) for value in first.values())
    assert len(set(first.values())) == len(STAGES)  # the stage is part of its fingerprint


async def test_fingerprints_are_built_without_document_text(session: AsyncSession) -> None:
    await confirm(session, *ALL_ITEMS)
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    for stage in STAGES:
        inputs = await case_stages.stage_inputs(session, ANGELA, stage)
        found = DOCUMENT_TEXT.search(json.dumps(inputs, default=str))
        assert found is None, f"{stage.value}: {found.group(0) if found else ''}"


async def test_a_document_file_name_is_not_an_input(session: AsyncSession) -> None:
    before = await fingerprints(session)
    await session.execute(
        sa.update(Document).where(Document.case_id == ANGELA).values(file_name="renamed.pdf")
    )
    assert changed(before, await fingerprints(session)) == set()


async def test_the_loan_record_feeds_intake_and_rules(session: AsyncSession) -> None:
    before = await fingerprints(session)
    await session.execute(
        sa.update(LoanRecord).where(LoanRecord.case_id == ANGELA).values(investor="Another")
    )
    assert changed(before, await fingerprints(session)) == {
        PipelineStage.INTAKE,
        PipelineStage.RULES,
    }


async def test_months_delinquent_feeds_the_rules(session: AsyncSession) -> None:
    before = await fingerprints(session)
    await session.execute(
        sa.update(LoanRecord).where(LoanRecord.case_id == ANGELA).values(months_delinquent=9)
    )
    assert changed(before, await fingerprints(session)) == {PipelineStage.RULES}


async def test_a_corrected_field_feeds_documents_budget_and_what_follows(
    session: AsyncSession,
) -> None:
    before = await fingerprints(session)
    await correct_field(session, "mortgage_statement", "past_due_amount", "6020.00")
    after = changed(before, await fingerprints(session))
    assert {PipelineStage.DOCUMENTS, PipelineStage.BUDGET, PipelineStage.RULES} <= after
    assert not after & {PipelineStage.INTAKE, PipelineStage.HARDSHIP_READING}


async def test_the_reference_date_and_the_names_feed_documents(session: AsyncSession) -> None:
    before = await fingerprints(session)
    case = await session.get(Case, ANGELA)
    assert case is not None
    case.borrower_names = [*(case.borrower_names or []), "Second Borrower"]
    await session.flush()
    assert changed(before, await fingerprints(session)) == {PipelineStage.DOCUMENTS}


async def test_a_new_extraction_of_the_letter_feeds_the_reading(session: AsyncSession) -> None:
    before = await fingerprints(session)
    letter = await hardship_runs.load_letter(session, ANGELA)
    assert letter is not None
    session.add(
        ExtractionRun(document_id=letter.document_id, doc_type="hardship_letter", active=True)
    )
    await session.flush()
    assert PipelineStage.HARDSHIP_READING in changed(before, await fingerprints(session))


async def test_a_confirmation_feeds_budget_confirmation_and_rules(session: AsyncSession) -> None:
    before = await fingerprints(session)
    await confirm(session, "duration")
    after = changed(before, await fingerprints(session))
    assert {PipelineStage.BUDGET, PipelineStage.CONFIRMATION, PipelineStage.RULES} <= after
    assert not after & {PipelineStage.INTAKE, PipelineStage.DOCUMENTS}


async def test_a_relabelled_statement_line_feeds_the_budget(session: AsyncSession) -> None:
    before = await fingerprints(session)
    line = await session.scalar(sa.select(Transaction.id).limit(1))
    await session.execute(
        sa.update(Transaction).where(Transaction.id == line).values(category="other")
    )
    await session.execute(
        sa.text("UPDATE transactions SET updated_at = now() WHERE id = :i"), {"i": line}
    )
    assert PipelineStage.BUDGET in changed(before, await fingerprints(session))


async def test_a_new_rules_run_and_an_override_feed_research_not_rules(
    session: AsyncSession,
) -> None:
    await confirm(session, *ALL_ITEMS)
    start = await fingerprints(session)
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    ran = await fingerprints(session)
    assert changed(start, ran) == {PipelineStage.RESEARCH, PipelineStage.REPORT}

    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="Employer confirmed the hours return",
    )
    assert changed(ran, await fingerprints(session)) == {
        PipelineStage.RESEARCH,
        PipelineStage.REPORT,
    }


async def test_a_completeness_override_feeds_research_only(session: AsyncSession) -> None:
    case = await session.get(Case, ANGELA)
    assert case is not None
    view = await completeness_runs.run_completeness(
        session, SPECIALIST, case, get_pipeline_config().config.checklist, get_analysis_config()
    )
    before = await fingerprints(session)
    missing = next(i for i in view.items() if i.status != "satisfied")
    await completeness_runs.set_override(
        session, SPECIALIST, ANGELA, missing.item_id, action="override", reason="Seen on paper"
    )
    assert changed(before, await fingerprints(session)) == {
        PipelineStage.RESEARCH,
        PipelineStage.REPORT,
    }


async def test_a_report_fingerprint_follows_the_research_it_was_written_from(
    session: AsyncSession,
) -> None:
    current = await case_stages.fingerprint(session, ANGELA, PipelineStage.RESEARCH)
    report = await case_stages.fingerprint(session, ANGELA, PipelineStage.REPORT)
    assert report == await case_stages.report_fingerprint(session, ANGELA, current)
    assert report != await case_stages.report_fingerprint(session, ANGELA, "0" * 64)


# --- statuses ------------------------------------------------------------------------------------


async def test_nothing_recorded_is_not_started(session: AsyncSession) -> None:
    found = await statuses(session)
    assert list(found) == [s.value for s in STAGES]
    assert set(found.values()) == {"not_started"}


async def test_recorded_outcomes_show_as_recorded(session: AsyncSession) -> None:
    for stage, outcome in (
        (PipelineStage.INTAKE, CaseStageOutcome.DONE),
        (PipelineStage.DOCUMENTS, CaseStageOutcome.BLOCKED),
        (PipelineStage.CONFIRMATION, CaseStageOutcome.WAITING),
        (PipelineStage.REPORT, CaseStageOutcome.FAILED),
    ):
        await case_stages.append_record(
            session,
            ANGELA,
            stage,
            outcome,
            await case_stages.fingerprint(session, ANGELA, stage),
            reason=None if outcome is CaseStageOutcome.DONE else "A reason",
        )
    found = await statuses(session)
    assert (found["intake"], found["documents"]) == ("done", "blocked")
    assert (found["confirmation"], found["report"]) == ("waiting", "failed")
    states = await case_stages.load_states(session, ANGELA)
    assert states[1].reason == "A reason" and states[1].finished_at is not None


async def test_the_newest_record_of_a_stage_is_its_current_one(session: AsyncSession) -> None:
    fp = await case_stages.fingerprint(session, ANGELA, PipelineStage.INTAKE)
    for outcome in (CaseStageOutcome.BLOCKED, CaseStageOutcome.DONE):
        await case_stages.append_record(session, ANGELA, PipelineStage.INTAKE, outcome, fp)
    assert (await statuses(session))["intake"] == "done"


async def test_the_stage_a_job_is_on_shows_running(session: AsyncSession) -> None:
    found = await statuses(session, running=PipelineStage.DOCUMENTS)
    assert found["documents"] == "running"


async def test_a_corrected_field_makes_the_later_stages_out_of_date(
    session: AsyncSession,
) -> None:
    await confirm(session, *ALL_ITEMS)
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    await record_all_done(session)
    assert set((await statuses(session)).values()) == {"done"}

    await correct_field(session, "mortgage_statement", "past_due_amount", "6020.00")
    found = await statuses(session)
    assert (found["intake"], found["hardship_reading"], found["confirmation"]) == (
        "done",
        "done",
        "done",
    )
    assert {found[s] for s in ("documents", "budget", "rules", "research", "report")} == {
        "out_of_date"
    }


async def test_a_stage_is_out_of_date_while_one_it_depends_on_is(session: AsyncSession) -> None:
    """The report's own inputs can match while the research it rests on does not."""
    await confirm(session, *ALL_ITEMS)
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    await record_all_done(session)
    await case_stages.append_record(
        session, ANGELA, PipelineStage.RESEARCH, CaseStageOutcome.DONE, "0" * 64
    )
    found = await statuses(session)
    assert (found["rules"], found["research"], found["report"]) == (
        "done",
        "out_of_date",
        "out_of_date",
    )


async def wait_for_confirmation(session: AsyncSession) -> None:
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    await record_all_done(session)
    await case_stages.append_record(
        session,
        ANGELA,
        PipelineStage.CONFIRMATION,
        CaseStageOutcome.WAITING,
        await case_stages.fingerprint(session, ANGELA, PipelineStage.CONFIRMATION),
    )


async def test_rules_are_out_of_date_behind_an_unfinished_confirmation(
    session: AsyncSession,
) -> None:
    await confirm(session, ALL_ITEMS[0])
    await wait_for_confirmation(session)
    found = await statuses(session)
    assert (found["confirmation"], found["rules"]) == ("waiting", "out_of_date")


async def test_a_wait_that_every_confirmation_has_answered_is_out_of_date(
    session: AsyncSession,
) -> None:
    """Nobody is waited on any more: the pass has to be carried on."""
    await confirm(session, *ALL_ITEMS)
    await wait_for_confirmation(session)
    found = await statuses(session)
    assert (found["confirmation"], found["rules"]) == ("out_of_date", "out_of_date")


# --- the next thing a person does ------------------------------------------------------------


async def next_kind(session: AsyncSession, **kwargs: object) -> str:
    states = await case_stages.load_states(session, ANGELA)
    return case_stages.next_action(states, **kwargs).kind  # type: ignore[arg-type]


async def test_next_action(session: AsyncSession) -> None:
    assert await next_kind(session) == "start"
    assert await next_kind(session, job_active=True) == "none"
    for outcome, kind in (
        (CaseStageOutcome.BLOCKED, "provide"),
        (CaseStageOutcome.FAILED, "rerun"),
        (CaseStageOutcome.WAITING, "confirm"),
    ):
        await case_stages.append_record(
            session,
            ANGELA,
            PipelineStage.INTAKE,
            outcome,
            await case_stages.fingerprint(session, ANGELA, PipelineStage.INTAKE),
            reason="No loan record",
        )
        assert await next_kind(session) == kind
    await confirm(session, *ALL_ITEMS)
    await recommendation_runs.run_recommendation_rules(session, ANGELA)
    await record_all_done(session)
    assert await next_kind(session) == "review"
    assert await next_kind(session, report_signed_off=True) == "none"
    await correct_field(session, "mortgage_statement", "past_due_amount", "6020.00")
    assert await next_kind(session) == "rerun"


async def test_next_action_wording_makes_no_decision(session: AsyncSession) -> None:
    states = await case_stages.load_states(session, ANGELA)
    words = re.compile(r"\b(approve|deny|offer|eligible|qualifies)", re.I)
    for kwargs in ({}, {"job_active": True}):
        assert not words.search(case_stages.next_action(states, **kwargs).message)


async def test_next_action_carries_timing_alerts_and_held_steps(session: AsyncSession) -> None:
    await case_events.record_event(
        session,
        SPECIALIST,
        ANGELA,
        kind=CaseEventKind.APPLICATION_RECEIVED,
        event_date=date(2026, 10, 12),
    )
    clock = await timing_runs.load(session, ANGELA)
    states = await case_stages.load_states(session, ANGELA)

    found = case_stages.next_action(states, timing_notes=timing_runs.notes(clock))

    assert found.kind == "start"
    assert found.message.startswith("Start the pipeline.")
    assert "is due soon: 2026-10-19." in found.message
    assert "Held: the release of the borrower status update" in found.message
    assert not re.search(r"\b(approve|deny|offer|eligible|qualifies)", found.message, re.I)
