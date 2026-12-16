"""The second review over HTTP (task T096, spec 002 user story 6): when a second, different
reviewer is needed, what they may do, what waits for them and what is locked meanwhile. A sign-off
and a return record a review; neither is a decision. Nothing here calls a real model.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import Role, WaterfallOption, WaterfallStatus
from app.db.models import AuditEvent, SignOff, WaterfallResult
from app.db.seed import user_id as seed_user_id
from app.services import review_conditions, second_review
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.security import CurrentUser, create_access_token
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.lm_pipeline_helpers import (
    ANGELA,
    SPECIALIST,
    SPECIALIST_ID,
    Fakes,
    angela_case,
    run_pass,
    to_the_end,
)
from tests.db.test_drafts_api import (
    MISSING,
    STATUS,
    SUMMARY,
    act,
    as_the_reader_leaves_them,
    draft,
)
from tests.db.test_endpoint_matrix import ENDPOINTS, Endpoint
from tests.db.test_lm_pipeline_api import BLOCKED, EVENTS, PIPELINE

CASE = f"/api/v1/cases/{ANGELA}"
LM = f"{CASE}/lm-recommendation"
SIGN_OFF = f"{LM}/latest/sign-off"
RETURN = f"{LM}/latest/return"
REVIEWER_ID = seed_user_id("lm_reviewer")
CONDITION = "forbearance.hardship_temporary"
IN_PROGRESS = (409, "second_review_in_progress")
Factory = async_sessionmaker[AsyncSession]

# Every write on a loss mitigation case is in one of these two lists.
LOCKED = {
    ("PUT", "/profile"),
    ("POST", "/documents"),
    ("PATCH", "/documents/{document_id}/fields/{field_name}"),
    ("PUT", "/documents/{document_id}/type"),
    ("POST", "/completeness"),
    ("PATCH", "/completeness/latest/items/{item_id}"),
    ("POST", "/hardship-assessment"),
    ("PUT", "/hardship-assessment/latest/confirmations"),
    ("PATCH", "/hardship-assessment/latest/budget/{line_id}"),
    ("POST", "/events"),
    ("POST", "/lm-pipeline"),
    ("POST", "/lm-recommendation"),
    ("POST", "/lm-recommendation/latest/agents/{agent}/rerun"),
    ("PUT", "/lm-recommendation/latest/conditions/{condition_id}/override"),
    ("POST", "/lm-recommendation/latest/annotations"),
    ("POST", "/drafts"),
    ("PATCH", "/drafts/{draft_id}/sections/{section_id}"),
    ("POST", "/drafts/{draft_id}/sections/{section_id}/regenerate"),
    ("POST", "/api/v1/lending/cases/{case_id}/loan-match/confirm"),
}
ALLOWED = {
    # reviews of what is there
    ("POST", "/lm-recommendation/latest/sign-off"),
    ("POST", "/lm-recommendation/latest/return"),
    ("POST", "/drafts/{draft_id}/review"),
    ("POST", "/drafts/{draft_id}/release"),
    # the compliance clock
    ("POST", "/compliance-clock/items/{item_id}/dealt-with"),
    ("POST", "/compliance-clock/items/{item_id}/hold-override"),
    # underwriting analyses: no loss mitigation result, report or draft reads them
    ("POST", "/income-analysis"),
    ("PATCH", "/income-analysis/latest/components/{component_id}"),
    ("PUT", "/loan-scenario"),
    ("POST", "/asset-liability"),
    ("PATCH", "/asset-liability/latest/transactions/{transaction_id}"),
    ("PATCH", "/asset-liability/latest/obligations/{obligation_id}"),
    ("POST", "/credit-analysis"),
}


def lm() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


def other() -> dict[str, str]:
    user = CurrentUser(id=str(REVIEWER_ID), name="Demo Reviewer", role=Role.LOSS_MITIGATION)
    return {"Authorization": f"Bearer {create_access_token(user)}"}


async def latest(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get(f"{LM}/latest", headers=lm())
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def sign(client: httpx.AsyncClient, who: dict[str, str], **body: Any) -> httpx.Response:
    return await client.post(SIGN_OFF, headers=who, json=body)


async def send_back(
    client: httpx.AsyncClient, who: dict[str, str], reason: str = "Check the override."
) -> httpx.Response:
    return await client.post(RETURN, headers=who, json={"reason": reason})


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def marks(review: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [(r["stage"], r["outcome"], r["current"]) for r in review["records"]]


async def override(session: AsyncSession, status: WaterfallStatus = WaterfallStatus.MET) -> None:
    await review_conditions.override_condition(
        session, SPECIALIST, ANGELA, CONDITION, status=status, reason="Seen on paper"
    )


async def with_an_override(session: AsyncSession, factory: Factory) -> Fakes:
    """A report written after a condition was overridden, so a second review is needed."""
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    fakes = Fakes()
    await to_the_end(session, factory, fakes)
    await override(session)
    await run_pass(session, factory, fakes)
    return fakes


async def test_an_override_needs_a_second_different_reviewer(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await with_an_override(session, session_factory)
    before = (await latest(docs_client))["review"]
    assert (before["state"], before["second_required"]) == ("not_reviewed", True)
    assert before["reasons"] == ["A rule condition was overridden."]

    first = await sign(docs_client, lm())
    assert first.status_code == 201, first.text
    assert first.json()["report_status"] == "in_review"
    body = await latest(docs_client)
    assert body["review"]["state"] == "awaiting_second"
    assert body["report"]["report"]["status"] == "in_review"
    assert code(await sign(docs_client, lm())) == (409, "same_reviewer")
    assert code(await send_back(docs_client, lm())) == (409, "same_reviewer")
    pipeline = (await docs_client.get(PIPELINE, headers=lm())).json()
    assert pipeline["next_action"]["kind"] == "review"
    assert "second reviewer" in pipeline["next_action"]["message"]

    second = await sign(docs_client, other())
    assert second.status_code == 201, second.text
    assert second.json()["report_status"] == "signed_off"
    done = await latest(docs_client)
    assert done["review"]["state"] == "reviewed"
    assert marks(done["review"]) == [("first", "reviewed", True), ("second", "reviewed", True)]
    assert code(await sign(docs_client, other())) == (409, "already_signed_off")

    records = (await session.scalars(sa.select(SignOff).order_by(SignOff.signed_at))).all()
    assert records[0].second_reasons == {
        "settings_version": get_pipeline_config().config.version,
        "reasons": ["overridden_condition"],
    }
    assert records[1].second_reasons is None
    assert records[0].basis_fingerprint == records[1].basis_fingerprint is not None
    events = (await docs_client.get(EVENTS, headers=lm(), params={"limit": 200})).json()
    assert BLOCKED.search(json.dumps([done["review"], pipeline, events])) is None


async def test_without_an_override_one_review_is_enough(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())

    signed = await sign(docs_client, lm())

    assert signed.json()["report_status"] == "signed_off", signed.text
    review = (await latest(docs_client))["review"]
    assert (review["state"], review["second_required"], review["reasons"]) == (
        "reviewed",
        False,
        [],
    )
    assert code(await send_back(docs_client, other())) == (409, "not_awaiting_second")
    record = await session.scalar(sa.select(SignOff))
    assert record is not None and record.second_reasons == {
        "settings_version": get_pipeline_config().config.version,
        "reasons": [],
    }


@pytest.mark.parametrize(
    "status", [WaterfallStatus.NOT_EVALUABLE, WaterfallStatus.NEEDS_CONFIRMATION]
)
def test_no_home_keeping_option_met_needs_a_second_review(status: WaterfallStatus) -> None:
    keeping = get_pipeline_config().config.second_review.home_keeping_options
    rows = [WaterfallResult(option=o, status=status, conditions=[]) for o in keeping]
    rows.append(
        WaterfallResult(
            option=WaterfallOption.SHORT_SALE, status=WaterfallStatus.MET, conditions=[]
        )
    )

    assert second_review.triggers(rows) == ["no_home_keeping_option_met"]

    rows[0].status = WaterfallStatus.MET
    assert second_review.triggers(rows) == []


async def test_a_return_goes_back_to_the_first_reviewer_and_stays_visible(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await with_an_override(session, session_factory)
    assert code(await send_back(docs_client, other())) == (409, "not_awaiting_second")
    await sign(docs_client, lm())
    assert (await send_back(docs_client, other(), "  ")).status_code == 422

    returned = await send_back(docs_client, other())

    assert returned.status_code == 200, returned.text
    review = returned.json()["review"]
    assert (review["state"], review["second_required"]) == ("returned", True)
    assert review["records"][-1]["note"] == "Check the override."
    assert returned.json()["report"]["report"]["status"] == "in_review"
    # a return is not listed as a review of the report
    assert len(returned.json()["report"]["sign_offs"]) == 1
    assert code(await sign(docs_client, other())) == (409, "awaiting_first_reviewer")
    pipeline = (await docs_client.get(PIPELINE, headers=lm())).json()
    assert "returned" in pipeline["next_action"]["message"]

    again = await sign(docs_client, lm())  # they may disagree and change nothing

    assert again.status_code == 201, again.text
    assert (await latest(docs_client))["review"]["state"] == "awaiting_second"
    assert (await sign(docs_client, other())).status_code == 201
    done = (await latest(docs_client))["review"]
    assert done["state"] == "reviewed"
    assert marks(done) == [
        ("first", "reviewed", True),
        ("second", "returned", True),
        ("first", "reviewed", True),
        ("second", "reviewed", True),
    ]
    event = await session.scalar(
        sa.select(AuditEvent).where(AuditEvent.action == "report.returned")
    )
    assert event is not None and event.actor_id == REVIEWER_ID


async def test_a_change_leaves_both_reviews_with_the_earlier_version(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    fakes = await with_an_override(session, session_factory)
    await sign(docs_client, lm())
    await sign(docs_client, other())

    await override(session, WaterfallStatus.NOT_MET)  # the rules' own answer: override removed

    changed = await latest(docs_client)
    assert changed["review"]["state"] == "not_reviewed"
    assert [r["current"] for r in changed["review"]["records"]] == [False, False]
    assert all(not s["current"] for s in changed["report"]["sign_offs"])

    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        CONDITION,
        status=WaterfallStatus.MET,
        reason="Checked again",
    )
    await run_pass(session, session_factory, fakes)
    after = (await latest(docs_client))["review"]
    assert (after["state"], after["second_required"]) == ("not_reviewed", True)
    assert [r["current"] for r in after["records"]] == [False, False]


async def test_only_the_status_update_waits_for_the_second_review(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await with_an_override(session, session_factory)
    drafts = {
        kind: await draft(docs_client, session_factory, fake_queue, kind)
        for kind in (STATUS, MISSING, SUMMARY)
    }
    for found in drafts.values():
        assert (await act(docs_client, found, "review", 1)).status_code == 200

    # before the first sign-off, too
    refused = await act(docs_client, drafts[STATUS], "release", 1)
    assert code(refused) == (409, "second_review_outstanding")
    await sign(docs_client, lm())
    refused = await act(docs_client, drafts[STATUS], "release", 1)
    assert code(refused) == (409, "second_review_outstanding")
    for kind in (MISSING, SUMMARY):
        released = await act(docs_client, drafts[kind], "release", 1)
        assert released.status_code == 200, released.text

    await sign(docs_client, other())

    released = await act(docs_client, drafts[STATUS], "release", 1)
    assert released.status_code == 200, released.text


def lm_writes() -> list[Endpoint]:
    return [
        e for e in ENDPOINTS if e.method != "GET" and e.is_case and Role.LOSS_MITIGATION in e.roles
    ]


def short(endpoint: Endpoint) -> tuple[str, str]:
    return endpoint.method, endpoint.path.removeprefix("/api/v1/cases/{case_id}")


def test_every_write_on_a_loss_mitigation_case_is_locked_or_listed_as_allowed() -> None:
    assert {short(e) for e in lm_writes()} == LOCKED | ALLOWED
    assert not LOCKED & ALLOWED


async def test_while_a_second_review_is_outstanding_only_the_first_reviewer_may_change_the_case(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await with_an_override(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING)
    documents = (await docs_client.get(f"{CASE}/documents", headers=lm())).json()["items"]
    await sign(docs_client, lm())
    fake_queue.calls.clear()
    names = {
        "case_id": str(ANGELA),
        "document_id": documents[0]["id"],
        "draft_id": found["id"],
        "section_id": "why_needed",
        "field_name": "net_pay_current",
        "item_id": "pay_stubs_30_days",
        "line_id": str(uuid.uuid4()),
        "condition_id": CONDITION,
        "agent": "critic",
    }

    for state in ("awaiting_second", "returned"):
        for endpoint in lm_writes():
            if short(endpoint) not in LOCKED:
                continue
            if short(endpoint) == ("POST", "/documents"):
                response = await docs_client.post(
                    f"{CASE}/documents", headers=other(), files=[("files", ("a.pdf", b"%PDF-1.4"))]
                )
            else:
                response = await docs_client.request(
                    endpoint.method,
                    endpoint.path.format(**names),
                    headers=other(),
                    json=endpoint.body,
                )
            assert code(response) == IN_PROGRESS, (state, short(endpoint), response.text)
        # An underwriting route an administrator could also use on this case.
        aside = await docs_client.post(
            f"/api/v1/lending/cases/{ANGELA}/documents/{documents[0]['id']}/set-aside",
            headers=auth_headers(Role.ADMIN),
            json={"text": "Wrong file."},
        )
        assert code(aside) == IN_PROGRESS, (state, aside.text)
        if state == "awaiting_second":
            assert (await send_back(docs_client, other())).status_code == 200
    assert fake_queue.calls == []

    note = await docs_client.post(
        f"{LM}/latest/annotations", headers=lm(), json={"section": "options", "text": "Seen."}
    )
    assert note.status_code == 201, note.text
    assert SPECIALIST_ID != REVIEWER_ID
