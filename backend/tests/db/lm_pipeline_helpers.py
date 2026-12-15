"""Angela Whitfield's case as the loss mitigation pipeline tests start from it, and how they run it.

Her documents are stored as the real reader leaves them, the letter included; nothing else has been
run. The letter reader, the statement labeller and the report agents' model are all fakes, so every
model call a test makes is one it can count. The report agents' models are put in place with
``model_override`` while a pass runs (``Fakes.active``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import jobs
from app.db.demo.loan_record import seed_loan_record
from app.db.enums import DocumentStatus, JobStatus, PipelineStage, Role
from app.db.models import AnalysisRun, Case, Document, ExtractionRun, Job, Report, WaterfallResult
from app.db.seed import case_id, seed
from app.db.seed import user_id as seed_user_id
from app.llm import gateway as gateway_module
from app.llm.gateway import Gateway
from app.llm.models import model_override
from app.llm.tasks import DocumentLine
from app.services import case_stages, hardship
from app.services.security import CurrentUser
from app.services.transaction_labels import FakeLabeller
from tests.agents.lm_fakes import LmFake
from tests.db.conftest import FakeQueue
from tests.db.test_hardship_budget_api import DATA, StubReader, seed_documents
from tests.llm.fakes import fake_config

ANGELA = case_id("Angela Whitfield — hardship")
SPECIALIST_ID = seed_user_id("lm_specialist")
SPECIALIST = CurrentUser(id=str(SPECIALIST_ID), name="Demo Specialist", role=Role.LOSS_MITIGATION)
ALL_ITEMS = ("primary_reason", "onset", "duration", "intent")
LM_DRAFT: dict[str, Any] = {
    "lender_view": "Foreclosure is a loss of 16,310.00 under illustrative settings.",
    "borrower_situation": "Hours were cut and the duration is unknown.",
    "option_reasons": [{"option": "loan_modification", "reason": "All conditions are met."}],
    "missing_information": ["The August 2026 bank statement."],
    "compliance_points": ["12 CFR 1024.41(b): check the date the application was received."],
    "items_for_human_review": ["Confirm the hardship duration."],
}


async def angela_case(
    session: AsyncSession, *, loan_record: bool = True, documents: bool = True, profile: bool = True
) -> uuid.UUID | None:
    """Seed the demo and Angela's case. Returns the hardship letter's document ID."""
    await seed(session, "demo-pass")
    case = await session.get(Case, ANGELA)
    assert case is not None
    if profile:
        case.borrower_names = ["Angela Whitfield"]
        case.reference_date = date.fromisoformat(DATA["borrower"]["reference_date"])
    else:
        case.borrower_names, case.reference_date = [], None
    if loan_record:
        await seed_loan_record(session, ANGELA, DATA["loan_record"])
    letter = None
    if documents:
        letter = await seed_documents(session)
        await mark_read(session, letter)
    await session.commit()
    return letter


async def mark_read(session: AsyncSession, document_id: uuid.UUID) -> None:
    """The letter as the document pipeline leaves it: read, with an active extraction run."""
    document = await session.get(Document, document_id)
    assert document is not None
    document.status = DocumentStatus.NEEDS_REVIEW
    session.add(
        ExtractionRun(
            document_id=document_id, doc_type="hardship_letter", active=True, provider="fake"
        )
    )
    await session.flush()


class Fakes:
    """The fakes one test uses, kept so it can count what was called."""

    def __init__(self, reader: Any = None, model: LmFake | None = None) -> None:
        self.reader = reader or StubReader()
        self.labeller = CountingLabeller()
        # By default the Supervisor calls no tool and the researchers look nothing up.
        self.model = model or LmFake(drafts=[LM_DRAFT], supervise=False, search=False)

    @property
    def calls(self) -> tuple[int, int, int]:
        """(letters read, labelling calls, report model calls)"""
        return (getattr(self.reader, "calls", 0), self.labeller.calls, len(self.model.requests))

    def deps(self) -> dict[str, Any]:
        return {"reader": self.reader, "labeller": self.labeller}

    @contextmanager
    def active(self) -> Iterator[None]:
        """The report agents' models, and the guideline assistant the classic Researcher asks."""
        classic = Gateway({"fake": self.model.classic}, fake_config())
        patch = pytest.MonkeyPatch()
        patch.setattr(gateway_module, "_default_gateway", classic)
        try:
            with model_override(self.model.factory):
                yield
        finally:
            patch.undo()


class CountingLabeller(FakeLabeller):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def label(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        return await super().label(*args, **kwargs)


class BadQuoteReader(StubReader):
    """Reads a letter whose lines no longer hold the quotes, so verification fails."""

    async def read(
        self, lines: Sequence[DocumentLine], *, application_reasons: Sequence[str]
    ) -> hardship.HardshipReading:
        changed = [DocumentLine(ln.page, ln.line, "Nothing of the quote.") for ln in lines]
        return await super().read(changed, application_reasons=application_reasons)


async def start(session: AsyncSession, queue: FakeQueue | None = None) -> Job:
    return await jobs.start_pipeline(session, queue or FakeQueue(), SPECIALIST, ANGELA)


async def work(factory: async_sessionmaker[AsyncSession], job_id: uuid.UUID, fakes: Fakes) -> None:
    """What the worker does with a queued pipeline job."""
    with fakes.active():
        await jobs.run_pipeline_job_lm(factory, job_id, SPECIALIST_ID, **fakes.deps())


async def run_pass(
    session: AsyncSession, factory: async_sessionmaker[AsyncSession], fakes: Fakes
) -> Job:
    """Start (or continue) the pipeline and work the job. Returns the job as it ended."""
    job = await start(session)
    await work(factory, job.id, fakes)
    await session.refresh(job)
    return job


async def confirm(
    session: AsyncSession, items: Sequence[str] = ALL_ITEMS, queue: FakeQueue | None = None
) -> None:
    await hardship.confirm_items(
        session, SPECIALIST, ANGELA, {i: hardship.ItemConfirmation() for i in items}
    )


async def to_the_end(
    session: AsyncSession, factory: async_sessionmaker[AsyncSession], fakes: Fakes
) -> Job:
    """A first pass to the pause, the four confirmations, and the resumed pass to the report."""
    job = await run_pass(session, factory, fakes)
    assert job.status == JobStatus.SUCCEEDED, job.error
    await confirm(session)
    return await run_pass(session, factory, fakes)


async def statuses(session: AsyncSession) -> dict[str, str]:
    session.expire_all()
    states = await case_stages.load_states(session, ANGELA)
    return {s.stage.value: s.status for s in states}


async def reason(session: AsyncSession, stage: PipelineStage) -> str | None:
    states = await case_stages.load_states(session, ANGELA)
    return next(s.reason for s in states if s.stage is stage)


async def count(session: AsyncSession, model: type, **where: Any) -> int:
    query = sa.select(sa.func.count()).select_from(model).filter_by(case_id=ANGELA, **where)
    return int(await session.scalar(query) or 0)


async def runs(session: AsyncSession, feature: str) -> list[AnalysisRun]:
    rows = await session.execute(
        sa.select(AnalysisRun)
        .where(AnalysisRun.case_id == ANGELA, AnalysisRun.feature == feature)
        .order_by(AnalysisRun.started_at, AnalysisRun.id)
    )
    return list(rows.scalars())


async def reports(session: AsyncSession) -> list[Report]:
    rows = await session.execute(
        sa.select(Report)
        .where(Report.case_id == ANGELA)
        .order_by(Report.created_at, Report.version)
    )
    return list(rows.scalars())


async def waterfall(session: AsyncSession) -> list[WaterfallResult]:
    newest = (await runs(session, "lm_recommendation"))[-1]
    rows = await session.execute(
        sa.select(WaterfallResult)
        .where(WaterfallResult.run_id == newest.id)
        .order_by(WaterfallResult.order_no)
    )
    return list(rows.scalars())
