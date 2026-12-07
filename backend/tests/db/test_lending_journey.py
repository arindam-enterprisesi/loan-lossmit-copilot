"""A personal loan from sign-up to a recorded outcome, through the real API and worker, with the
rule-based reader standing in for the model.
"""

from __future__ import annotations

from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import Role
from app.db.seed import seed, user_id
from app.services.fake_reader import FakeClassifier, FakeExtractor
from app.services.ingestion_config import get_ingestion_config
from app.services.security import CurrentUser, create_access_token
from app.storage import Storage
from app.worker import process_documents, run_agents
from tests.data import helpers  # noqa: F401  (puts data/ on the path)
from tests.db.conftest import FakeQueue

from synthetic.barbados import APPLICANTS, answers, documents  # isort: skip

BORROWER = "/api/v1/borrower"
LENDING = "/api/v1/lending"
PASSWORD = "a-long-password"


def _staff(username: str) -> dict[str, str]:
    user = CurrentUser(id=str(user_id(username)), name=username, role=Role.ADMIN)
    return {"Authorization": f"Bearer {create_access_token(user)}"}


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    return response.json()  # type: ignore[no-any-return]


async def _read_documents(
    queue: FakeQueue, storage: Storage, factory: async_sessionmaker[AsyncSession]
) -> None:
    context = {
        "storage": storage,
        "session_factory": factory,
        "ingestion_config": get_ingestion_config(),
        "classifier": FakeClassifier(),
        "extractor": FakeExtractor(),
    }
    calls, queue.calls = queue.calls, []
    for function, args, _ in calls:
        if function == "process_documents":
            await process_documents(context, *args)


async def _draft_memo(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    queue: FakeQueue,
    factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    """Ask for the memo and run its job, as the worker would."""
    queue.calls.clear()
    await _ok(await client.post(f"{url}/memo", headers=headers))
    ((_, args, _),) = queue.calls
    queue.calls.clear()
    await run_agents({"session_factory": factory}, *args)
    return await _ok(await client.get(url, headers=headers))


async def _apply(
    client: httpx.AsyncClient, applicant: Any, email: str
) -> tuple[str, dict[str, str]]:
    account = await _ok(
        await client.post(
            f"{BORROWER}/register",
            json={"email": email, "name": applicant.name, "password": PASSWORD},
        ),
        201,
    )
    me = {"Authorization": f"Bearer {account['access_token']}"}
    started = await _ok(
        await client.post(f"{BORROWER}/applications", json={"kind": "personal_loan"}, headers=me),
        201,
    )
    case = f"{BORROWER}/applications/{started['id']}"
    await _ok(
        await client.put(
            f"{case}/answers",
            headers=me,
            json={
                "answers": answers(applicant),
                "amount": applicant.amount,
                "term_months": applicant.term,
                "purpose": applicant.purpose,
            },
        )
    )
    await _ok(
        await client.post(
            f"{case}/consents", headers=me, json={"keys": ["data_processing", "credit_bureau"]}
        )
    )
    for name, data in documents(applicant).items():
        await _ok(
            await client.post(
                f"{case}/documents",
                headers=me,
                files={"file": (name, data, "application/pdf")},
            ),
            202,
        )
    return started["id"], me


async def test_a_personal_loan_from_sign_up_to_a_recorded_outcome(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    case_id, me = await _apply(docs_client, APPLICANTS[0], "marcus@example.test")
    first, second = _staff("admin"), _staff("admin2")
    file_url = f"{LENDING}/cases/{case_id}"

    # A draft is the borrower's alone.
    assert (await docs_client.get(file_url, headers=first)).status_code == 404
    await _read_documents(fake_queue, s3_storage, session_factory)
    mine = await _ok(
        await docs_client.post(f"{BORROWER}/applications/{case_id}/submit", headers=me)
    )
    assert mine["status_label"] == "With our team"
    assert "assessment" not in mine  # no ratios, rules or scores for the borrower

    # A borrower cannot reach staff routes, and another borrower cannot see this file.
    assert (await docs_client.get(f"{LENDING}/dashboard", headers=me)).status_code == 403
    assert (await docs_client.get("/api/v1/cases", headers=me)).status_code == 403
    _, other = await _apply(docs_client, APPLICANTS[2], "trevor@example.test")
    hidden = await docs_client.get(f"{BORROWER}/applications/{case_id}", headers=other)
    assert hidden.status_code == 404

    file = await _ok(await docs_client.get(file_url, headers=first))
    figures = {f["name"]: f["value"] for f in file["assessment"]["figures"]}
    assert figures["gross_income_used"] == "5000.00"
    assert figures["annual_rate"] == "7.50"
    assert file["assessment"]["lane"] == "no_exceptions_found", file["assessment"]["rules"]
    assert file["assessment"]["second_review_reasons"] == ["above_credit_officer_authority"]
    # A personal loan never reaches a mortgage screen.
    mortgage = await _ok(await docs_client.get("/api/v1/cases", headers=first))
    assert case_id not in [c["id"] for c in mortgage["items"]]

    outcome = {"outcome": "proceed", "reasons": "Checks reviewed; within the limits."}
    blocked = await docs_client.post(f"{file_url}/outcome", headers=first, json=outcome)
    assert blocked.json()["code"] == "outcome_blocked"

    for kind in ("employer", "sanctions_aml", "existing_exposure"):
        await _ok(
            await docs_client.post(
                f"{file_url}/checks",
                headers=first,
                json={"kind": kind, "result": "clear", "note": "Phone call and register search."},
            )
        )
    file = await _draft_memo(docs_client, file_url, first, fake_queue, session_factory)
    assert file["report"]["current"] is True
    file = await _ok(await docs_client.post(f"{file_url}/memo/sign-off", headers=first, json={}))
    assert file["report"]["status"] == "in_review"  # a second person is needed
    again = await docs_client.post(f"{file_url}/memo/sign-off", headers=first, json={})
    assert again.status_code == 409
    file = await _ok(await docs_client.post(f"{file_url}/memo/sign-off", headers=second, json={}))
    assert file["report"]["status"] == "signed_off"

    file = await _ok(await docs_client.post(f"{file_url}/outcome", headers=first, json=outcome))
    assert file["case"]["status"] == "outcome_recorded"
    locked = await docs_client.post(
        f"{file_url}/checks",
        headers=first,
        json={"kind": "employer", "result": "clear", "note": "x"},
    )
    assert locked.json()["code"] == "file_locked"
    mine = await _ok(await docs_client.get(f"{BORROWER}/applications/{case_id}", headers=me))
    assert mine["status_label"] == "Outcome recorded"
    assert "proceed" not in str(mine).lower()
    file = await _ok(
        await docs_client.post(
            f"{file_url}/reopen", headers=first, json={"text": "A new payslip arrived."}
        )
    )
    assert file["case"]["status"] == "with_our_team"
    assert [o["outcome"] for o in file["outcomes"]] == ["proceed"]  # the old record is kept


async def test_revised_terms_are_answered_by_the_borrower_and_decide_nothing(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    case_id, me = await _apply(docs_client, APPLICANTS[1], "shanelle@example.test")
    await _read_documents(fake_queue, s3_storage, session_factory)
    await _ok(await docs_client.post(f"{BORROWER}/applications/{case_id}/submit", headers=me))
    first, second = _staff("admin"), _staff("admin2")
    file_url = f"{LENDING}/cases/{case_id}"
    file = await _ok(await docs_client.get(file_url, headers=first))
    assert file["assessment"]["lane"] == "exceptions_to_review", file["assessment"]["rules"]

    smaller = {"amount": "5000.00", "term_months": 48}
    early = await docs_client.post(f"{file_url}/terms/send", headers=first, json=smaller)
    assert early.json()["code"] == "terms_blocked"
    for kind in ("employer", "sanctions_aml", "existing_exposure"):
        await _ok(
            await docs_client.post(
                f"{file_url}/checks",
                headers=first,
                json={"kind": kind, "result": "clear", "note": "Checked."},
            )
        )
    compared = await _ok(
        await docs_client.post(f"{file_url}/terms/simulate", headers=first, json=smaller)
    )
    for rule in compared["proposed"]["rules"]:
        if rule["status"] in ("exception", "outside"):
            raised = await _ok(
                await docs_client.post(
                    f"{file_url}/exceptions",
                    headers=first,
                    json={
                        "rule_id": rule["rule_id"],
                        "reason": "Long, stable employment.",
                        "compensating_factors": "Salary paid to this bank.",
                    },
                )
            )
            found = next(e for e in raised["exceptions"] if e["rule_id"] == rule["rule_id"])
            own = await docs_client.post(
                f"{file_url}/exceptions/{found['id']}/review", headers=first, json={}
            )
            assert own.json()["code"] == "second_person_needed"
            await _ok(
                await docs_client.post(
                    f"{file_url}/exceptions/{found['id']}/review", headers=second, json={}
                )
            )
    if file["assessment"]["second_review_reasons"]:
        await _draft_memo(docs_client, file_url, first, fake_queue, session_factory)
        for who in (first, second):
            await _ok(await docs_client.post(f"{file_url}/memo/sign-off", headers=who, json={}))
    sent = await _ok(await docs_client.post(f"{file_url}/terms/send", headers=first, json=smaller))
    assert sent["case"]["status"] == "waiting_for_response"
    assert sent["application"]["amount"] == "15000.00"  # what was asked for never changes

    mine = await _ok(await docs_client.get(f"{BORROWER}/applications/{case_id}", headers=me))
    assert mine["revised_terms"]["revised"]["amount"] == "5000.00"
    assert mine["revised_terms"]["answer_by"]

    # Unanswered for longer than BB-22 allows, they close; the same terms can be sent again.
    await session.execute(
        sa.text("UPDATE loan_term_proposals SET created_at = now() - interval '15 days'")
    )
    await session.commit()
    late = await _ok(await docs_client.get(f"{BORROWER}/applications/{case_id}", headers=me))
    assert late["revised_terms"] is None and late["status_label"] == "With our team"
    sent = await _ok(await docs_client.post(f"{file_url}/terms/send", headers=first, json=smaller))
    assert [p["status"] for p in sent["proposals"]] == ["expired", "sent"]
    answered = await _ok(
        await docs_client.post(
            f"{BORROWER}/applications/{case_id}/revised-terms",
            headers=me,
            json={"accept": True},
        )
    )
    assert answered["status_label"] == "With our team"
    file = await _ok(await docs_client.get(file_url, headers=first))
    assert file["outcomes"] == []
    assert file["proposals"][-1]["status"] == "accepted"
    count = await session.scalar(sa.text("SELECT count(*) FROM application_outcomes"))
    assert count == 0


async def test_asking_for_more_replacing_files_and_withdrawing_terms(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    await seed(session, PASSWORD)
    case_id, me = await _apply(docs_client, APPLICANTS[0], "marcus2@example.test")
    await _read_documents(fake_queue, s3_storage, session_factory)
    await _ok(await docs_client.post(f"{BORROWER}/applications/{case_id}/submit", headers=me))
    first = _staff("admin")
    file_url = f"{LENDING}/cases/{case_id}"
    mine = f"{BORROWER}/applications/{case_id}"

    options = await _ok(await docs_client.get(f"{BORROWER}/options", headers=me))
    assert [c["key"] for c in options["consents"]] == ["data_processing", "credit_bureau"]
    listed = await _ok(await docs_client.get(f"{BORROWER}/applications", headers=me))
    assert [a["id"] for a in listed["items"]] == [case_id]
    queue = await _ok(
        await docs_client.get(f"{LENDING}/cases?product=personal_loan", headers=first)
    )
    assert [c["id"] for c in queue["items"]] == [case_id]

    # A request moves the file to the borrower, and their answer brings it back.
    await _ok(
        await docs_client.post(
            f"{file_url}/information-request",
            headers=first,
            json={"text": "Please send last month's bank statement."},
        )
    )
    view = await _ok(await docs_client.get(mine, headers=me))
    assert view["status"] == "more_information_needed" and "bank statement" in view["request"]
    view = await _ok(await docs_client.post(f"{mine}/request-answered", headers=me))
    assert view["status"] == "with_our_team"
    await _ok(
        await docs_client.post(
            f"{file_url}/information-request", headers=first, json={"text": "One more thing."}
        )
    )
    file = await _ok(
        await docs_client.post(f"{file_url}/information-request/cancel", headers=first)
    )
    assert file["case"]["status"] == "with_our_team" and file["request"] is None

    # Only what a person releases reaches the borrower, and it may not read as a decision.
    refused = await docs_client.post(
        f"{file_url}/messages", headers=first, json={"text": "Your loan is approved."}
    )
    assert refused.json()["code"] == "decision_wording"
    await _ok(
        await docs_client.post(
            f"{file_url}/messages", headers=first, json={"text": "We are looking at your file."}
        )
    )
    view = await _ok(await docs_client.get(mine, headers=me))
    assert [m["body"] for m in view["messages"]] == ["We are looking at your file."]

    # A wrong file is kept, shown to staff as set aside, and no longer counts.
    file = await _ok(await docs_client.get(file_url, headers=first))
    letter = next(d for d in file["documents"] if d["type"] == "job_letter")
    file = await _ok(
        await docs_client.post(
            f"{file_url}/documents/{letter['id']}/set-aside",
            headers=first,
            json={"text": "Wrong employer."},
        )
    )
    assert next(d for d in file["documents"] if d["id"] == letter["id"])["set_aside"] is True
    assert file["assessment"]["lane"] == "information_missing"
    view = await _ok(await docs_client.get(mine, headers=me))
    assert letter["id"] not in [d["id"] for d in view["documents"]]

    # Withdrawing needs terms to be open.
    none = await docs_client.post(f"{file_url}/terms/withdraw", headers=first)
    assert none.json()["code"] == "no_terms"

    # Refer leaves the borrower where they were; staff see it marked.
    await _draft_memo(docs_client, file_url, first, fake_queue, session_factory)
    await _ok(await docs_client.post(f"{file_url}/memo/sign-off", headers=first, json={}))
    await _ok(
        await docs_client.post(f"{file_url}/memo/sign-off", headers=_staff("admin2"), json={})
    )
    file = await _ok(
        await docs_client.post(
            f"{file_url}/outcome",
            headers=first,
            json={"outcome": "refer", "reasons": "Needs a second look."},
        )
    )
    assert file["case"]["status_label"] == "Referred"
    view = await _ok(await docs_client.get(mine, headers=me))
    assert view["status_label"] == "With our team"
    board = await _ok(await docs_client.get(f"{LENDING}/dashboard", headers=first))
    assert board["personal_banking"]["outcomes"] == {"refer": 1}
    assert board["personal_banking"]["portfolio"]["limits"][0]["limit"] == "5.00%"
