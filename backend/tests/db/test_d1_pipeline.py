"""Upload to review with the d1 readers in the pipeline.

The first test uses a stand-in decision model. The second calls the real one on made-up documents:
``uv run pytest -m live tests/db/test_d1_pipeline.py`` (needs ``LIQUID_API_KEY``). Both use a
fallback that fails, so a pass means d1 itself read the document.
"""

from __future__ import annotations

import os

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.llm.env import load_provider_env
from app.llm.reader import load_reader_config
from app.services.d1_reader import D1Classifier, D1Extractor
from app.storage import Storage
from tests.conftest import Rendered
from tests.db.test_pipeline import (
    NET_PAY_MESSAGE,
    SEPTEMBER,
    STUB,
    Failing,
    document,
    flags_of,
    one,
    run,
    seeded,  # noqa: F401  (the autouse fixture that seeds the demo cases)
    upload_files,
)
from tests.services.test_d1_reader import CONFIG, FakeD1

REGULAR = "Regular | 80.00 | 34.50 | 2,760.00 | 52,440.00"
FEDERAL = "Federal income tax | 428.30 | 8,137.70"
PERIOD = "Pay period: 2026-09-14 to 2026-09-27"


def stand_in() -> FakeD1:
    return FakeD1(
        {
            "title": ("EARNINGS STATEMENT", "EARNINGS STATEMENT"),
            "employer_name": (
                "Cedar Valley Manufacturing, Inc.",
                "Cedar Valley Manufacturing, Inc.",
            ),
            "employee_name": ("Employee: Daniel Reyes", "Daniel Reyes"),
            "pay_period_start": (PERIOD, "2026-09-14"),
            "pay_period_end": (PERIOD, "2026-09-27"),
            "gross_pay_current": ("Gross pay, current period 3,070.50", "3,070.50"),
            "total_deductions_current": (
                "Less deductions, current period 1,036.89",
                "1,036.89",
            ),
            "net_pay_current": ("Net Pay 2,083.61", "2,083.61"),
        },
        {
            "earnings.description": [(REGULAR, "Regular")],
            "deductions.description": [(FEDERAL, "Federal income tax")],
        },
        probabilities={"pay_stub": 0.98},
    )


async def test_a_stub_read_by_d1_reaches_review_with_its_arithmetic_flag(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    s3_storage: Storage,
    session_factory: async_sessionmaker[AsyncSession],
    rendered: Rendered,
) -> None:
    body = await upload_files(docs_client, rendered, [STUB])
    [doc] = body["documents"]
    transport = httpx.MockTransport(stand_in())

    await run(
        body,
        s3_storage,
        session_factory,
        classifier=D1Classifier(Failing(), config=CONFIG, transport=transport),
        extractor=D1Extractor(Failing(), config=CONFIG, transport=transport),
    )

    d = await document(session, doc["id"])
    assert (d.status, d.doc_type, d.doc_type_certainty) == ("needs_review", "pay_stub", "high")
    assert d.borrower == "Daniel Reyes"
    run_row = await one(session, "SELECT provider, model, prompt_id FROM extraction_runs")
    assert tuple(run_row) == ("liquid", "d1.3", "d1-read@1")
    messages = [f.message for f in await flags_of(session, doc["id"], only_open=True)]
    assert NET_PAY_MESSAGE in messages


load_provider_env()


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("LIQUID_API_KEY", "").strip(), reason="no Liquid API key")
async def test_the_real_d1_takes_documents_from_upload_to_review(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    s3_storage: Storage,
    session_factory: async_sessionmaker[AsyncSession],
    rendered: Rendered,
) -> None:
    config = load_reader_config()
    body = await upload_files(docs_client, rendered, [STUB, SEPTEMBER])

    await run(
        body,
        s3_storage,
        session_factory,
        classifier=D1Classifier(Failing(), config=config),
        extractor=D1Extractor(Failing(), config=config),
    )

    stub, statement = [await document(session, d["id"]) for d in body["documents"]]
    assert (stub.doc_type, statement.doc_type) == ("pay_stub", "bank_statement")
    assert stub.borrower == statement.borrower == "Daniel Reyes"
    messages = [f.message for f in await flags_of(session, body["documents"][0]["id"])]
    assert NET_PAY_MESSAGE in messages
    print(stub.status, stub.summary, statement.status, statement.summary, sep="\n")
