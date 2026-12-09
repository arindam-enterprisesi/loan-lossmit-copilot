"""A borrower asks for help with a mortgage: the loan is matched quietly, attached only when a
person confirms it, and the loss mitigation pipeline then starts.
"""

from __future__ import annotations

import io

import httpx
import sqlalchemy as sa
from reportlab.pdfgen import canvas
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.demo.servicing import seed_servicing_accounts
from app.db.enums import CaseEventKind, Role
from app.db.models import CaseEvent, LoanRecord
from app.db.seed import seed, user_id
from app.services.security import CurrentUser, create_access_token
from tests.db.conftest import FakeQueue

BORROWER = "/api/v1/borrower"
LENDING = "/api/v1/lending"


def _pdf() -> bytes:
    out = io.BytesIO()
    page = canvas.Canvas(out)
    page.drawString(72, 720, "Hardship letter")
    page.save()
    return out.getvalue()


def _staff() -> dict[str, str]:
    user = CurrentUser(id=str(user_id("admin")), name="admin", role=Role.ADMIN)
    return {"Authorization": f"Bearer {create_access_token(user)}"}


async def _request(client: httpx.AsyncClient, email: str, postal: str) -> tuple[str, dict]:
    account = await client.post(
        f"{BORROWER}/register",
        json={"email": email, "name": "Marcia Bennett", "password": "a-long-password"},
    )
    me = {"Authorization": f"Bearer {account.json()['access_token']}"}
    started = await client.post(f"{BORROWER}/applications", json={"kind": "hardship"}, headers=me)
    case_id = started.json()["id"]
    saved = await client.put(
        f"{BORROWER}/applications/{case_id}/answers",
        headers=me,
        json={
            "answers": {
                "full_name": "Marcia Bennett",
                "loan_number": "8800550031",
                "date_of_birth": "1979-09-03",
                "postal_code": postal,
            }
        },
    )
    assert saved.status_code == 200, saved.text
    sent = await client.post(
        f"{BORROWER}/applications/{case_id}/documents",
        headers=me,
        files={"file": ("letter.pdf", _pdf(), "application/pdf")},
    )
    assert sent.status_code == 202, sent.text
    return case_id, me


async def test_a_loan_is_attached_only_after_a_person_confirms_it(
    docs_client: httpx.AsyncClient, session: AsyncSession, fake_queue: FakeQueue
) -> None:
    await seed(session, "a-long-password")
    await seed_servicing_accounts(session)
    await session.commit()
    case_id, me = await _request(docs_client, "marcia@example.test", "43215")
    wrong_id, wrong_me = await _request(docs_client, "other@example.test", "99999")

    # The first upload counts as receipt.
    received = await session.scalar(
        sa.select(CaseEvent.kind).where(CaseEvent.case_id == sa.cast(case_id, sa.Uuid))
    )
    assert received == CaseEventKind.APPLICATION_RECEIVED
    # Neither borrower is told whether the details matched.
    right = (await docs_client.get(f"{BORROWER}/applications/{case_id}", headers=me)).json()
    wrong = (await docs_client.get(f"{BORROWER}/applications/{wrong_id}", headers=wrong_me)).json()
    for view in (right, wrong):
        assert "loan_match" not in view and "matched" not in str(view).lower()
    assert await session.scalar(sa.select(sa.func.count()).select_from(LoanRecord)) == 0

    staff = _staff()
    file = (await docs_client.get(f"{LENDING}/cases/{case_id}", headers=staff)).json()
    assert file["loan_match"]["matched_name"] == "Marcia Bennett"
    unmatched = (await docs_client.get(f"{LENDING}/cases/{wrong_id}", headers=staff)).json()
    assert unmatched["loan_match"]["matched_name"] is None
    refused = await docs_client.post(
        f"{LENDING}/cases/{wrong_id}/loan-match/confirm", headers=staff, json={}
    )
    assert refused.json()["code"] == "no_match"

    fake_queue.calls.clear()
    done = await docs_client.post(
        f"{LENDING}/cases/{case_id}/loan-match/confirm", headers=staff, json={}
    )
    assert done.status_code == 200, done.text
    assert done.json()["loan_match"]["status"] == "confirmed"
    assert [function for function, _, _ in fake_queue.calls] == ["run_lm_pipeline"]
    record = await session.scalar(sa.select(LoanRecord))
    assert record is not None and record.loan_id == "8800550031"
    # One open case per loan.
    again = await docs_client.post(
        f"{LENDING}/cases/{wrong_id}/loan-match/confirm",
        headers=staff,
        json={"loan_number": "8800550031"},
    )
    assert again.json()["code"] == "already_open"
