"""What a person must look at before Proceed, what staff can correct, and what a borrower can
stop. Through the real API and worker, with the rule-based reader standing in for the model.
"""

from __future__ import annotations

from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import CaseStatus
from app.db.models import Case, PolicyEvaluation
from app.db.seed import seed
from app.storage import Storage
from tests.data import helpers  # noqa: F401  (puts data/ on the path)
from tests.db.conftest import FakeQueue
from tests.db.test_lending_journey import (
    BORROWER,
    LENDING,
    PASSWORD,
    _apply,
    _ok,
    _read_documents,
    _staff,
)

from synthetic.barbados import APPLICANTS  # isort: skip


async def _submitted(
    client: httpx.AsyncClient,
    session: AsyncSession,
    factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    queue: FakeQueue,
    who: int,
) -> tuple[str, str, dict[str, str]]:
    """(staff URL, borrower URL, borrower headers) of a submitted application."""
    await seed(session, PASSWORD)
    case_id, me = await _apply(client, APPLICANTS[who], f"{APPLICANTS[who].slug}@example.test")
    await _read_documents(queue, storage, factory)
    await _ok(await client.post(f"{BORROWER}/applications/{case_id}/submit", headers=me))
    return f"{LENDING}/cases/{case_id}", f"{BORROWER}/applications/{case_id}", me


def _figures(file: dict[str, Any]) -> dict[str, str]:
    return {f["name"]: f["value"] for f in file["assessment"]["figures"]}


def _rules(file: dict[str, Any]) -> dict[str, str]:
    return {r["rule_id"]: r["status"] for r in file["assessment"]["rules"]}


async def test_the_documents_are_checked_for_age_name_and_salary(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    url, _, _ = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue, 0)
    file = await _ok(await docs_client.get(url, headers=_staff("admin")))
    rules = _rules(file)
    for rule in ("R-DOC-PAYSLIP", "R-DOC-ADDRESS", "R-DOC-LETTER", "R-DOC-STATEMENT"):
        assert rules[rule] == "within", file["assessment"]["rules"]
    assert rules["R-ID-EXPIRY"] == "within"
    compared = {c["key"]: c["status"] for c in file["assessment"]["comparisons"]}
    for key in ("payslip_name", "letter_name", "statement_name", "salary_in_account"):
        assert compared[key] == "matches", file["assessment"]["comparisons"]
    labels = {c["key"]: c["label"] for c in file["assessment"]["comparisons"]}
    assert labels["income"] == "Gross monthly income (payslips)"
    assert labels["debts"] == "Monthly debt payments (credit report)"
    assert file["points"] == []


async def test_mismatches_and_review_results_must_be_looked_at(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    url, _, _ = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue, 1)
    admin = _staff("admin")

    # Staff correct an answer: the borrower's own is kept, with who changed it and why.
    asked_more = await docs_client.post(
        f"{url}/answers", headers=admin, json={"changes": {"amount": "1.00"}, "reason": "x"}
    )
    assert asked_more.status_code == 422  # what was asked for is never edited
    file = await _ok(
        await docs_client.post(
            f"{url}/answers",
            headers=admin,
            json={"changes": {"date_of_birth": "1986-02-14"}, "reason": "Typed on the phone."},
        )
    )
    (correction,) = file["corrections"]
    assert correction["reason"] == "Typed on the phone." and correction["by"]
    assert correction["changes"] == [
        {"field": "date_of_birth", "before": "1985-02-14", "after": "1986-02-14"}
    ]

    runs = sa.select(sa.func.count()).select_from(PolicyEvaluation)
    before = await session.scalar(runs)
    await _ok(
        await docs_client.post(
            f"{url}/answers",
            headers=admin,
            json={"changes": {"employer_name": "Another Employer Ltd"}, "reason": "New name."},
        )
    )
    assert await session.scalar(runs) == (before or 0) + 1  # the memo would be out of date
    file = await _ok(await docs_client.get(url, headers=admin))

    points = {p["key"]: p for p in file["points"]}
    assert {"compare:date_of_birth", "rule:R-DSR", "rule:R-CONSOLIDATION"} <= set(points)
    blockers = " ".join(file["outcome_blockers"]["proceed"])
    assert "Date of birth: does not match" in blockers
    assert "Date of birth" not in " ".join(file["outcome_blockers"]["do_not_proceed"])

    missing = await docs_client.post(
        f"{url}/points", headers=admin, json={"key": "rule:R-AGE", "note": "x"}
    )
    assert missing.status_code == 404
    for key in points:
        file = await _ok(
            await docs_client.post(
                f"{url}/points", headers=admin, json={"key": key, "note": "Seen and checked."}
            )
        )
    assert all(p["looked_at"] for p in file["points"])
    assert "looked at" not in " ".join(file["outcome_blockers"]["proceed"])


async def test_debts_paid_off_other_income_and_existing_borrowing(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    url, _, _ = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue, 1)
    admin = _staff("admin")
    file = await _ok(await docs_client.get(url, headers=admin))
    loan = next(d for d in file["debts"] if d["balance"] == "9500.00")
    assert _rules(file)["R-EXPOSURE"] == "exception"

    marked = {"key": loan["key"], "paid_off": True, "note": "Settlement letter seen."}
    file = await _ok(await docs_client.post(f"{url}/debts", headers=admin, json=marked))
    assert _figures(file)["unsecured_exposure"] == "19200.00"
    assert _figures(file)["debt_payments_counted"] == "210.00"
    assert _rules(file)["R-EXPOSURE"] == "within"
    file = await _ok(
        await docs_client.post(f"{url}/debts", headers=admin, json={**marked, "paid_off": False})
    )
    assert _figures(file)["unsecured_exposure"] == "28700.00"

    # Other income counts only once proof is recorded.
    file = await _ok(
        await docs_client.post(
            f"{url}/answers",
            headers=admin,
            json={"changes": {"monthly_other_income": "500.00"}, "reason": "Added by phone."},
        )
    )
    assert _figures(file)["gross_income_used"] == "4200.00"
    file = await _ok(
        await docs_client.post(
            f"{url}/checks",
            headers=admin,
            json={
                "kind": "other_income",
                "result": "clear",
                "note": "Twelve months of receipts.",
                "amount": "500.00",
            },
        )
    )
    assert _figures(file)["gross_income_used"] == "4550.00"  # 4,200 + 70% of 500

    file = await _ok(
        await docs_client.post(
            f"{url}/checks",
            headers=admin,
            json={"kind": "existing_exposure", "result": "issue_found", "note": "Late card."},
        )
    )
    assert _rules(file)["R-EXISTING"] == "exception"


async def test_one_open_application_and_the_borrower_can_withdraw_it(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    url, mine, me = await _submitted(
        docs_client, session, session_factory, s3_storage, fake_queue, 0
    )
    again = {"kind": "personal_loan"}
    second = await docs_client.post(f"{BORROWER}/applications", json=again, headers=me)
    assert second.json()["code"] == "already_open"

    view = await _ok(await docs_client.post(f"{mine}/withdraw", headers=me))
    assert view["status_label"] == "Withdrawn" and view["can_withdraw"] is False
    locked = await docs_client.post(
        f"{url}/checks",
        headers=_staff("admin"),
        json={"kind": "employer", "result": "clear", "note": "x"},
    )
    assert locked.json()["code"] == "file_locked"
    assert (await docs_client.post(f"{mine}/withdraw", headers=me)).status_code == 409
    await _ok(await docs_client.post(f"{BORROWER}/applications", json=again, headers=me), 201)


async def test_a_locked_mortgage_file_takes_no_new_analysis(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await seed(session, PASSWORD)
    case = await session.scalar(sa.select(Case).where(Case.case_ref == "LP-0001"))
    assert case is not None
    case.status = CaseStatus.WITHDRAWN
    await session.commit()
    for path in ("income-analysis", "asset-liability", "credit-analysis", "underwriting-report"):
        refused = await client.post(f"/api/v1/cases/{case.id}/{path}", headers=_staff("admin"))
        assert refused.json()["code"] == "file_locked", (path, refused.text)


async def test_a_second_hardship_request_is_not_blocked(
    docs_client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await seed(session, PASSWORD)
    joined = await _ok(
        await docs_client.post(
            f"{BORROWER}/register",
            json={"name": "A Borrower", "email": "twice@example.test", "password": PASSWORD},
        ),
        201,
    )
    me = {"Authorization": f"Bearer {joined['access_token']}"}
    for _ in range(2):
        await _ok(
            await docs_client.post(
                f"{BORROWER}/applications", json={"kind": "hardship"}, headers=me
            ),
            201,
        )
