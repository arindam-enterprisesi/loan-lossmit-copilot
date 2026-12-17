"""What a borrower is told about their files, and when an application can be sent."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import DocumentStatus
from app.db.models import AuditEvent, Document
from app.db.seed import seed
from app.services import flags, intake_checks
from app.storage import Storage
from tests.conftest import Rendered
from tests.db.conftest import FakeQueue
from tests.db.test_lending_journey import BORROWER, PASSWORD, _ok, _read_documents

from synthetic.barbados import APPLICANTS, answers, documents  # isort: skip

APPLICANT = APPLICANTS[0]


async def _start(
    client: httpx.AsyncClient, email: str, kind: str = "personal_loan"
) -> tuple[str, dict[str, str]]:
    account = await _ok(
        await client.post(
            f"{BORROWER}/register",
            json={"email": email, "name": APPLICANT.name, "password": PASSWORD},
        ),
        201,
    )
    me = {"Authorization": f"Bearer {account['access_token']}"}
    started = await _ok(
        await client.post(f"{BORROWER}/applications", json={"kind": kind}, headers=me), 201
    )
    case = f"{BORROWER}/applications/{started['id']}"
    await _ok(
        await client.put(
            f"{case}/answers",
            headers=me,
            json={
                "answers": answers(APPLICANT),
                "amount": APPLICANT.amount,
                "term_months": APPLICANT.term,
                "purpose": APPLICANT.purpose,
            },
        )
    )
    await _ok(
        await client.post(
            f"{case}/consents", headers=me, json={"keys": ["data_processing", "credit_bureau"]}
        )
    )
    return case, me


async def _upload(
    client: httpx.AsyncClient, case: str, me: dict[str, str], files: dict[str, bytes]
) -> None:
    for name, data in files.items():
        await _ok(
            await client.post(
                f"{case}/documents",
                headers=me,
                files={"file": (name, data, "application/pdf")},
            ),
            202,
        )


async def test_nothing_is_sent_while_a_required_document_is_missing_or_being_read(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "one@example.test")
    files = documents(APPLICANT)
    payslip = next(name for name in files if "payslip" in name)
    await _upload(docs_client, case, me, {payslip: files[payslip]})

    view = await _ok(await docs_client.get(case, headers=me))
    assert view["documents"][0]["state"] == "reading"
    assert "a file is still being read" in view["missing_to_submit"]

    await _read_documents(fake_queue, s3_storage, session_factory)
    view = await _ok(await docs_client.get(case, headers=me))
    assert view["documents"][0]["state"] == "accepted"
    assert {n["key"]: n["provided"] for n in view["still_needed"]}["payslips"] is True
    refused = await docs_client.post(f"{case}/submit", headers=me, json={"send_anyway": True})
    assert refused.status_code == 422
    assert "Proof of address" in refused.json()["message"]


async def test_old_documents_are_named_and_can_still_be_sent_for_a_person_to_check(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "old@example.test")
    old = date.today() - timedelta(days=200)
    await _upload(docs_client, case, me, documents(APPLICANT, as_of=old))
    await _read_documents(fake_queue, s3_storage, session_factory)

    view = await _ok(await docs_client.get(case, headers=me))
    assert view["missing_to_submit"] == []
    warned = {w["key"]: w["message"] for w in view["warnings"]}
    assert "payslip_max_age_days" in warned
    assert "from the last 45 days" in warned["payslip_max_age_days"]

    refused = await docs_client.post(f"{case}/submit", headers=me)
    assert refused.status_code == 422
    assert refused.json()["code"] == "check_documents"
    sent = await _ok(
        await docs_client.post(f"{case}/submit", headers=me, json={"send_anyway": True})
    )
    assert sent["status"] != "draft" and sent["warnings"] == []
    recorded = await session.scalar(
        sa.select(AuditEvent).where(AuditEvent.action == "application.sent_with_warnings")
    )
    assert recorded is not None and "payslip_max_age_days" in recorded.after["warnings"]


async def test_an_unreadable_file_asks_for_a_clearer_copy_and_does_not_count(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
    rendered: Rendered,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "blur@example.test")
    broken = rendered.read("broken/corrupt_bank_statement.pdf")
    await _upload(docs_client, case, me, {"statement.pdf": broken})
    await _read_documents(fake_queue, s3_storage, session_factory)

    view = await _ok(await docs_client.get(case, headers=me))
    (document,) = view["documents"]
    assert document["state"] == "unreadable"
    assert "clearer copy" in document["message"]
    assert {n["key"]: n["provided"] for n in view["still_needed"]}["bank_statements"] is False


async def test_a_scan_too_poor_on_every_page_asks_for_a_clearer_copy(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "faint@example.test")
    files = documents(APPLICANT)
    payslip = next(name for name in files if "payslip" in name)
    await _upload(docs_client, case, me, {payslip: files[payslip]})
    await _read_documents(fake_queue, s3_storage, session_factory)
    stored = await session.scalar(sa.select(Document))
    assert stored is not None

    async def state_with(code: str) -> str:
        await flags.raise_flag(
            session,
            case_id=stored.case_id,
            entity_type="document",
            entity_id=stored.id,
            code=code,
            severity="warning",
            message="too poor",
        )
        await session.commit()
        view = await _ok(await docs_client.get(case, headers=me))
        return str(view["documents"][0]["state"])

    assert await state_with("DI-W702") == "accepted"  # some pages: for staff to see
    assert await state_with("DI-W703") == "unreadable"


async def test_a_borrower_says_what_their_own_file_is_and_no_one_elses(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "mine@example.test")
    other_case, other = await _start(docs_client, "theirs@example.test")
    files = documents(APPLICANT)
    name = next(iter(files))
    await _upload(docs_client, case, me, {name: files[name]})
    await _read_documents(fake_queue, s3_storage, session_factory)
    (document,) = (await _ok(await docs_client.get(case, headers=me)))["documents"]
    url = f"{case}/documents/{document['id']}/type"

    refused = await docs_client.put(url, headers=other, json={"doc_type": "job_letter"})
    assert refused.status_code == 404
    elsewhere = await docs_client.put(
        f"{other_case}/documents/{document['id']}/type",
        headers=other,
        json={"doc_type": "job_letter"},
    )
    assert elsewhere.status_code == 404

    view = await _ok(await docs_client.put(url, headers=me, json={"doc_type": "job_letter"}))
    assert view["documents"][0]["type"] == "job_letter"


async def test_a_short_mortgage_file_is_named_before_it_is_sent(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
    rendered: Rendered,
) -> None:
    await seed(session, PASSWORD)
    await session.commit()
    case, me = await _start(docs_client, "home@example.test", "mortgage")
    names = [
        "pay_stub_2026-09-27.pdf",
        "w2_2025.pdf",
        "form_1040_2025.pdf",
        "bank_statement_2026-09.pdf",
    ]
    await _upload(docs_client, case, me, {n: rendered.read(f"daniel_reyes/{n}") for n in names})
    await _read_documents(fake_queue, s3_storage, session_factory)

    view = await _ok(await docs_client.get(case, headers=me))
    assert all(n["provided"] for n in view["still_needed"])
    warned = {w["key"] for w in view["warnings"]}
    # A fortnight of pay and one month of statements. The stand-in reader finds no tax year on the
    # W-2, which is left for staff rather than reported as too little.
    assert warned == {"pay_stubs_30_days", "bank_statements_2_months"}
    assert "credit_report_120_days" not in warned
    assert not any(APPLICANT.name in w["message"] for w in view["warnings"])


def test_our_reader_failing_is_not_the_borrowers_problem() -> None:
    document = Document(status=DocumentStatus.FAILED, doc_type="pay_stub")
    note: Any = intake_checks._note(document, set(), {"pay_stub"})
    assert (note.state, note.message) == ("accepted", "Received. Our team will check it.")


def test_a_warning_does_not_name_the_documents_twice() -> None:
    """The checklist's reason starts with the noun, and the borrower's line already has a label."""
    alone = "Bank statements: a document is incomplete (a page is missing)"
    added = "1 of 2 months found; bank statements: a document is incomplete (a page is missing)"
    assert intake_checks._plain(alone, "bank statements") == (
        "a document is incomplete (a page is missing)"
    )
    assert intake_checks._plain(added, "bank statements") == (
        "1 of 2 months found; a document is incomplete (a page is missing)"
    )
