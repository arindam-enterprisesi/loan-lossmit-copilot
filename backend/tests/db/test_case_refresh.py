"""What a person's change does to a case that has been through the pipeline (research R4 and R5;
task T016): the stages that are plain code are recalculated at once with no model call, the AI work
is shown as out of date until someone starts it, and nothing earlier is overwritten.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import jobs
from app.db.enums import (
    AgentName,
    AnalysisFeature,
    DocumentStatus,
    JobStatus,
    ReportKind,
    Role,
    WaterfallStatus,
)
from app.db.models import (
    BudgetLine,
    CompletenessResult,
    Document,
    ExtractionRun,
    Job,
    SignOff,
)
from app.llm.gateway import Gateway
from app.services import (
    budget_runs,
    case_pipeline,
    completeness_runs,
    hardship,
    hardship_runs,
    pipeline,
    review_conditions,
)
from app.services.transaction_labels import FakeLabeller
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.lm_pipeline_helpers import (
    ANGELA,
    SPECIALIST,
    Fakes,
    angela_case,
    confirm,
    count,
    reports,
    run_pass,
    runs,
    statuses,
    to_the_end,
    waterfall,
)
from tests.db.test_agents import RoutingModel, gateway
from tests.db.test_hardship_budget_api import StubReader, doc
from tests.db.test_income_api import seed_document

LM = f"/api/v1/cases/{ANGELA}/lm-recommendation"
Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def no_model_after_this(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every gateway call made outside a test's own fakes is listed, so a test can show that a
    recalculation made none."""
    calls: list[str] = []
    run = Gateway.run

    async def counted(self: Gateway, task: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(task)
        return await run(self, task, *args, **kwargs)

    monkeypatch.setattr(Gateway, "run", counted)
    return calls


@pytest.fixture
async def finished(session: AsyncSession, session_factory: Factory) -> Fakes:
    """Angela taken through the whole pipeline."""
    await angela_case(session)
    fakes = Fakes()
    job = await to_the_end(session, session_factory, fakes)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert set((await statuses(session)).values()) == {"done"}
    return fakes


def headers() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


async def latest(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get(f"{LM}/latest", headers=headers())
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def sign(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(f"{LM}/latest/sign-off", json={}, headers=headers())


async def document(session: AsyncSession, doc_type: str) -> Document:
    found = await session.scalar(
        sa.select(Document)
        .where(Document.case_id == ANGELA, Document.doc_type == doc_type)
        .order_by(Document.created_at)
        .limit(1)
    )
    assert found is not None
    return found


async def correct_past_due(client: httpx.AsyncClient, session: AsyncSession, value: str) -> None:
    statement = await document(session, "mortgage_statement")
    version = await session.scalar(
        sa.text(
            "SELECT f.version FROM fields f JOIN extraction_runs r ON r.id = f.run_id "
            "WHERE f.document_id = :d AND f.name = 'past_due_amount' AND r.active"
        ),
        {"d": statement.id},
    )
    response = await client.patch(
        f"/api/v1/cases/{ANGELA}/documents/{statement.id}/fields/past_due_amount",
        json={
            "action": "correct",
            "value": value,
            "reason": "Misread",
            "expected_version": version,
        },
        headers=headers(),
    )
    assert response.status_code == 200, response.text
    session.expire_all()


async def rules_runs(session: AsyncSession) -> int:
    return len(await runs(session, AnalysisFeature.LM_RECOMMENDATION))


# --- recalculated at once ------------------------------------------------------------------------


async def test_a_corrected_value_recalculates_the_code_and_marks_the_report_out_of_date(
    client: httpx.AsyncClient,
    session: AsyncSession,
    finished: Fakes,
    no_model_after_this: list[str],
) -> None:
    before = await latest(client)
    assert before["report_out_of_date"] is False
    no_model_after_this.clear()
    calls = finished.calls

    await correct_past_due(client, session, "6020.00")

    assert (no_model_after_this, finished.calls) == ([], calls)
    found = await statuses(session)
    assert {found[s] for s in ("documents", "budget", "confirmation", "rules")} == {"done"}
    assert (found["research"], found["report"]) == ("out_of_date", "out_of_date")
    after = await latest(client)
    assert after["run_id"] != before["run_id"] and after["report_out_of_date"] is True
    assert after["report"]["report"]["id"] == before["report"]["report"]["id"]
    assert await rules_runs(session) == 2  # the earlier evaluation is kept
    refused = await sign(client)
    assert (refused.status_code, refused.json()["code"]) == (409, "no_report")


async def test_a_confirmation_changed_afterwards_reaches_the_rules_at_once(
    session: AsyncSession, finished: Fakes, no_model_after_this: list[str]
) -> None:
    no_model_after_this.clear()

    await hardship.confirm_items(
        session,
        SPECIALIST,
        ANGELA,
        {"duration": hardship.ItemConfirmation("temporary", "The employer confirmed it")},
    )

    assert no_model_after_this == []
    assert {r.option.value: r.status.value for r in await waterfall(session)}["forbearance"] == (
        "met"
    )
    found = await statuses(session)
    assert (found["rules"], found["report"]) == ("done", "out_of_date")


async def test_a_budget_adjustment_recalculates_the_budget_and_what_rests_on_it(
    session: AsyncSession, finished: Fakes, no_model_after_this: list[str]
) -> None:
    view = await hardship_runs.latest(session, ANGELA)
    assert view is not None
    line = await session.scalar(
        sa.select(BudgetLine).where(BudgetLine.run_id == view.run.id).order_by(BudgetLine.id)
    )
    assert line is not None
    no_model_after_this.clear()

    await budget_runs.adjust_line(
        session,
        SPECIALIST,
        ANGELA,
        view.run,
        line.id,
        amount=Decimal("10.00"),
        reason="Partly a one-off",
    )

    assert no_model_after_this == []
    found = await statuses(session)
    assert found["budget"] == "done" and found["report"] == "out_of_date"


async def test_a_completeness_override_survives_the_recalculation(
    client: httpx.AsyncClient, session: AsyncSession, finished: Fakes
) -> None:
    first = await completeness_runs.latest_view(session, ANGELA)
    assert first is not None
    missing = next(i for i in first.items() if i.status != "satisfied")

    await completeness_runs.set_override(
        session, SPECIALIST, ANGELA, missing.item_id, action="override", reason="Seen on paper"
    )
    found = await statuses(session)
    assert (found["documents"], found["rules"], found["research"]) == (
        "done",
        "done",
        "out_of_date",
    )
    await correct_past_due(client, session, "6020.00")

    assert len(await runs(session, AnalysisFeature.COMPLETENESS)) == 2
    newest = (await runs(session, AnalysisFeature.COMPLETENESS))[-1]
    items = await session.scalar(
        sa.select(CompletenessResult.items).where(CompletenessResult.run_id == newest.id)
    )
    kept = next(i for i in items or [] if i["item_id"] == missing.item_id)
    assert kept["override"]["reason"] == "Seen on paper"


async def test_a_condition_override_leaves_the_rules_current(
    session: AsyncSession, finished: Fakes
) -> None:
    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="The employer confirmed it",
    )
    await case_pipeline.refresh_code_stages(session, ANGELA)

    found = await statuses(session)
    assert (found["rules"], found["research"], found["report"]) == (
        "done",
        "out_of_date",
        "out_of_date",
    )
    assert await rules_runs(session) == 1


async def test_a_document_type_change_waits_until_the_document_is_read_again(
    session: AsyncSession, session_factory: Factory, finished: Fakes
) -> None:
    stub = await document(session, "pay_stub")
    stub.status = DocumentStatus.PROCESSING  # a type change queues the reading again
    await session.commit()
    await case_pipeline.refresh_code_stages(session, ANGELA)
    assert (await statuses(session))["documents"] == "out_of_date"

    stub = await document(session, "pay_stub")
    stub.status = DocumentStatus.NEEDS_REVIEW
    await session.commit()
    await pipeline._recalculate_cases(session_factory, [stub.id])

    found = await statuses(session)
    assert (found["documents"], found["budget"], found["rules"]) == ("done", "done", "done")


# --- what code alone cannot bring up to date -----------------------------------------------------


async def add_statement(session: AsyncSession) -> None:
    """A further bank statement whose lines nobody has labelled yet."""
    facts = doc("bank_statement")[0]["facts"]
    values = {
        "institution_name": facts["bank"],
        "account_holder": "Angela Whitfield",
        "account_last4": facts["account_last4"],
        "statement_period_start": "2026-10-01",
        "statement_period_end": "2026-10-15",
        "opening_balance": "100.00",
        "closing_balance": "90.00",
        "txn_001_date": "2026-10-02",
        "txn_001_description": "GROCER",
        "txn_001_amount": "-10.00",
    }
    await seed_document(session, ANGELA, "bank_statement", values, minutes=60)
    await session.commit()


async def test_a_new_statement_leaves_the_budget_out_of_date_until_the_pipeline_labels_it(
    session: AsyncSession,
    session_factory: Factory,
    finished: Fakes,
    no_model_after_this: list[str],
) -> None:
    await add_statement(session)
    no_model_after_this.clear()
    rules_before = await rules_runs(session)

    await case_pipeline.refresh_code_stages(session, ANGELA)

    assert no_model_after_this == []
    found = await statuses(session)
    assert (found["documents"], found["budget"], found["rules"]) == (
        "done",
        "out_of_date",
        "out_of_date",
    )
    assert await rules_runs(session) == rules_before

    again = Fakes()
    job = await run_pass(session, session_factory, again)

    assert job.status == JobStatus.SUCCEEDED, job.error
    assert (again.reader.calls, again.labeller.calls) == (0, 1)
    # Labelling the new line is the budget's own work: it does not leave the budget out of date.
    assert (await statuses(session))["budget"] == "done"


async def test_rules_wait_for_a_new_reading_to_be_confirmed(
    client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory, finished: Fakes
) -> None:
    job = Job(kind=hardship.HARDSHIP_JOB_KIND, case_id=ANGELA, status=JobStatus.QUEUED)
    session.add(job)
    await session.commit()
    await hardship.run_hardship_job(
        session_factory, job.id, None, reader=StubReader(), labeller=FakeLabeller()
    )
    before = await rules_runs(session)

    await correct_past_due(client, session, "6020.00")

    found = await statuses(session)
    assert found["rules"] == "out_of_date" and found["confirmation"] != "done"
    assert await rules_runs(session) == before


async def test_rules_wait_while_the_hardship_reading_is_out_of_date(
    client: httpx.AsyncClient, session: AsyncSession, finished: Fakes
) -> None:
    letter = await hardship_runs.load_letter(session, ANGELA)
    assert letter is not None
    await replace_extraction(session, letter.document_id)
    before = await rules_runs(session)

    await correct_past_due(client, session, "6020.00")

    found = await statuses(session)
    assert (found["hardship_reading"], found["rules"]) == ("out_of_date", "out_of_date")
    assert await rules_runs(session) == before


async def replace_extraction(session: AsyncSession, document_id: uuid.UUID) -> None:
    await session.execute(
        sa.update(ExtractionRun)
        .where(ExtractionRun.document_id == document_id)
        .values(active=False)
    )
    session.add(ExtractionRun(document_id=document_id, doc_type="hardship_letter", active=True))
    await session.commit()


# --- changes made while something is running -----------------------------------------------------


class ReplacedWhileRead(StubReader):
    def __init__(self, change: Callable[[], Awaitable[None]]) -> None:
        super().__init__()
        self.change = change

    async def read(self, *args: Any, **kwargs: Any) -> Any:
        reading = await super().read(*args, **kwargs)
        await self.change()
        return reading


async def test_a_change_made_during_a_pass_leaves_its_result_out_of_date(
    session: AsyncSession, session_factory: Factory
) -> None:
    letter = await angela_case(session)
    assert letter is not None

    async def change() -> None:
        async with session_factory() as other:
            await replace_extraction(other, letter)

    await run_pass(session, session_factory, Fakes(reader=ReplacedWhileRead(change)))

    assert (await statuses(session))["hardship_reading"] == "out_of_date"


class ChangedWhileWritten(RoutingModel):
    def __init__(self, change: Callable[[], Awaitable[None]], draft: dict[str, Any]) -> None:
        super().__init__([draft])
        self.change: Callable[[], Awaitable[None]] | None = change

    async def complete(self, request: Any) -> Any:
        name = request.output_model.__name__ if request.output_model else ""
        if name == "LmDraftV2" and self.change is not None:
            change, self.change = self.change, None
            await change()
        return await super().complete(request)


async def test_a_change_made_while_the_report_is_written_leaves_it_out_of_date(
    session: AsyncSession, session_factory: Factory
) -> None:
    from tests.db.lm_pipeline_helpers import LM_DRAFT

    await angela_case(session)
    await run_pass(session, session_factory, Fakes())
    await confirm(session)

    async def change() -> None:
        async with session_factory() as other:
            await review_conditions.override_condition(
                other,
                SPECIALIST,
                ANGELA,
                "forbearance.hardship_temporary",
                status=WaterfallStatus.MET,
                reason="The employer confirmed it",
            )

    fakes = Fakes(model=ChangedWhileWritten(change, LM_DRAFT))
    job = await run_pass(session, session_factory, fakes)

    assert job.status == JobStatus.SUCCEEDED, job.error
    found = await statuses(session)
    assert (found["research"], found["report"]) == ("out_of_date", "out_of_date")


# --- out-of-date research and sign-off ----------------------------------------------------------


async def override(session: AsyncSession) -> None:
    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="The employer confirmed it",
    )


@pytest.mark.parametrize("agent", [AgentName.WRITER, AgentName.CRITIC])
async def test_writing_again_from_out_of_date_research_leaves_the_report_out_of_date(
    client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    finished: Fakes,
    agent: AgentName,
) -> None:
    await override(session)
    written = len(await reports(session))
    job = await jobs.start_agents(session, FakeQueue(), SPECIALIST, ANGELA, "lm", agent)

    await jobs.run_agents_job(
        session_factory, job.id, None, "lm", agent.value, gateway=gateway(finished.model)
    )

    await session.refresh(job)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert len(await reports(session)) == written + 1
    found = await statuses(session)
    assert (found["research"], found["report"]) == ("out_of_date", "out_of_date")
    refused = await sign(client)
    assert (refused.status_code, refused.json()["code"]) == (409, "out_of_date")


async def test_running_research_and_report_again_lets_the_review_be_recorded(
    client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory, finished: Fakes
) -> None:
    await override(session)
    assert (await sign(client)).json()["code"] == "out_of_date"

    again = Fakes()
    job = await run_pass(session, session_factory, again)

    assert job.status == JobStatus.SUCCEEDED, job.error
    assert again.reader.calls == 0 and again.model.requests
    assert await rules_runs(session) == 1
    assert set((await statuses(session)).values()) == {"done"}
    body = await latest(client)
    assert body["report_out_of_date"] is False
    assert (await sign(client)).status_code == 201


async def test_an_earlier_review_of_an_out_of_date_report_is_not_current(
    client: httpx.AsyncClient, session: AsyncSession, finished: Fakes
) -> None:
    assert (await sign(client)).status_code == 201
    signed = (await latest(client))["report"]
    assert signed["report"]["status"] == "signed_off" and signed["sign_offs"][0]["current"] is True

    await correct_past_due(client, session, "6020.00")

    shown = (await latest(client))["report"]
    assert shown["report"]["status"] == "in_review"
    assert [s["current"] for s in shown["sign_offs"]] == [False]
    assert await count(session, SignOff) == 1  # nothing recorded is changed
    kept = [r for r in await reports(session) if r.kind == ReportKind.LM_RECOMMENDATION]
    assert [r.status.value for r in kept] == ["signed_off"]


async def test_a_stage_nobody_ran_is_left_alone(session: AsyncSession) -> None:
    """A case that never had a pipeline pass is not recalculated behind anyone's back."""
    await angela_case(session)
    await case_pipeline.refresh_code_stages(session, ANGELA)
    assert set((await statuses(session)).values()) == {"not_started"}
    assert await runs(session, AnalysisFeature.COMPLETENESS) == []
