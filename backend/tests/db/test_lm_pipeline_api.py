"""The loss mitigation pipeline over HTTP (task T017): start it, see where the case stands, read its
event log, and what confirming, running the rules and signing off answer around it.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import JobStatus, PipelineStage, Role, WaterfallStatus
from app.db.models import Job, LoanRecord
from app.db.seed import case_id
from app.services import review_conditions
from app.services.queue import PIPELINE_FUNCTION
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.lm_pipeline_helpers import (
    ALL_ITEMS,
    ANGELA,
    SPECIALIST,
    Fakes,
    angela_case,
    run_pass,
    to_the_end,
    work,
)
from tests.db.test_hardship_budget_api import DATA

DANIEL = case_id("Daniel Reyes — purchase")
PIPELINE = f"/api/v1/cases/{ANGELA}/lm-pipeline"
EVENTS = f"{PIPELINE}/events"
LM = f"/api/v1/cases/{ANGELA}/lm-recommendation"
CONFIRMATIONS = f"/api/v1/cases/{ANGELA}/hardship-assessment/latest/confirmations"
BLOCKED = re.compile(r"\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b", re.I)
Factory = async_sessionmaker[AsyncSession]


def lm() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


async def get(client: httpx.AsyncClient, path: str = PIPELINE, **params: Any) -> dict[str, Any]:
    response = await client.get(path, headers=lm(), params=params)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def start(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(PIPELINE, headers=lm())


def stage(body: dict[str, Any], name: str) -> dict[str, Any]:
    return next(s for s in body["stages"] if s["stage"] == name)


async def put(client: httpx.AsyncClient, *items: str) -> httpx.Response:
    return await client.put(CONFIRMATIONS, json={i: {} for i in items}, headers=lm())


# --- where the case stands -----------------------------------------------------------------------


async def test_before_the_first_start_every_stage_is_not_started(
    docs_client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)

    body = await get(docs_client)

    assert (body["run_id"], body["job"]) == (None, None)
    assert [s["stage"] for s in body["stages"]] == [s.value for s in PipelineStage]
    assert {s["status"] for s in body["stages"]} == {"not_started"}
    assert body["next_action"]["kind"] == "start" and body["next_action"]["message"]
    assert body["rule_set"]["banner"].startswith("Illustrative")


async def test_a_case_with_no_loan_record_has_no_rule_set_and_the_rules_cannot_be_run(
    docs_client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session, loan_record=False)

    assert (await get(docs_client))["rule_set"] is None
    refused = await docs_client.post(LM, headers=lm())

    assert (refused.status_code, refused.json()["code"]) == (409, "no_loan_record")


async def test_an_investor_with_no_rule_set_is_refused(
    docs_client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    await session.execute(
        sa.update(LoanRecord)
        .where(LoanRecord.case_id == ANGELA)
        .values(investor="Nobody In Particular")
    )
    await session.commit()

    refused = await docs_client.post(LM, headers=lm())

    assert (refused.status_code, refused.json()["code"]) == (409, "no_rule_set")
    assert (await get(docs_client))["rule_set"] is None


# --- starting ------------------------------------------------------------------------------------


async def test_a_start_is_accepted_and_a_second_one_returns_the_same_job(
    docs_client: httpx.AsyncClient, session: AsyncSession, fake_queue: FakeQueue
) -> None:
    await angela_case(session)

    first, second = await start(docs_client), await start(docs_client)

    assert (first.status_code, second.status_code) == (202, 202), first.text
    job = first.json()["job"]
    assert second.json()["job"]["id"] == job["id"] and job["status"] == "queued"
    assert [call[0] for call in fake_queue.calls] == [PIPELINE_FUNCTION]
    body = await get(docs_client)
    assert body["job"]["id"] == job["id"] and body["next_action"]["kind"] == "none"


async def test_a_start_that_cannot_be_queued_is_a_503(
    docs_client: httpx.AsyncClient, session: AsyncSession, fake_queue: FakeQueue
) -> None:
    await angela_case(session)
    fake_queue.fail = True

    response = await start(docs_client)

    assert response.status_code == 503, response.text


async def test_who_may_use_the_pipeline(
    docs_client: httpx.AsyncClient, session: AsyncSession, fake_queue: FakeQueue
) -> None:
    await angela_case(session)
    underwriter, admin = auth_headers(Role.UNDERWRITER), auth_headers(Role.ADMIN)

    for method, path in (("POST", PIPELINE), ("GET", PIPELINE), ("GET", EVENTS)):
        hidden = await docs_client.request(method, path, headers=underwriter)
        assert (hidden.status_code, hidden.json()["message"]) == (404, "Case not found"), path
        other = await docs_client.request(
            method, path.replace(str(ANGELA), str(DANIEL)), headers=lm()
        )
        assert other.status_code == 404, path
    assert (await docs_client.post(PIPELINE, headers=admin)).status_code == 403
    assert (await docs_client.get(PIPELINE, headers=admin)).status_code == 200
    assert (await docs_client.get(EVENTS, headers=admin)).status_code == 200
    assert fake_queue.calls == []


# --- through a pass ------------------------------------------------------------------------------


async def test_a_pass_stops_at_the_confirmation_and_confirming_resumes_it(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await angela_case(session)
    fakes = Fakes()
    job = await run_pass(session, session_factory, fakes)
    assert job.status == JobStatus.SUCCEEDED, job.error

    paused = await get(docs_client)

    assert paused["run_id"] and paused["job"]["status"] == "succeeded"
    assert stage(paused, "confirmation")["status"] == "waiting"
    assert stage(paused, "confirmation")["reason"]
    assert stage(paused, "research")["status"] == "not_started"
    assert paused["next_action"]["kind"] == "confirm"
    assert stage(paused, "intake")["output"]["type"] == "loan_record"
    assert stage(paused, "hardship_reading")["output"]["type"] == "analysis_run"
    assert stage(paused, "budget")["output"]["type"] == "analysis_run"
    assert stage(paused, "budget")["reason"] is None and stage(paused, "budget")["finished_at"]

    part = await put(docs_client, "duration", "intent")
    assert part.status_code == 200 and part.json()["resumed_job"] is None, part.text
    fake_queue.calls.clear()
    rest = await put(docs_client, "primary_reason", "onset")
    resumed = rest.json()["resumed_job"]

    assert resumed["status"] == "queued"
    assert [call[0] for call in fake_queue.calls] == [PIPELINE_FUNCTION]
    await work(session_factory, uuid.UUID(resumed["id"]), fakes)
    done = await get(docs_client)
    assert {s["status"] for s in done["stages"]} == {"done"}
    assert done["next_action"]["kind"] == "review"
    assert stage(done, "report")["output"]["type"] == "report"

    signed = await docs_client.post(f"{LM}/latest/sign-off", json={}, headers=lm())
    assert signed.status_code == 201, signed.text
    assert (await get(docs_client))["next_action"]["kind"] == "none"
    assert BLOCKED.search(json.dumps([paused, done, await get(docs_client, EVENTS)])) is None

    again = await put(docs_client, *ALL_ITEMS)
    assert again.json()["resumed_job"] is None  # no pass is paused


async def test_confirmations_are_kept_when_the_pass_cannot_be_resumed(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await angela_case(session)
    await run_pass(session, session_factory, Fakes())
    fake_queue.fail = True

    response = await put(docs_client, *ALL_ITEMS)

    assert response.status_code == 503, response.text
    assert "saved" in response.json()["message"]
    saved = await get(docs_client, f"/api/v1/cases/{ANGELA}/hardship-assessment/latest")
    assert saved["profile"]["intent"]["confirmation"] is not None
    waiting = await session.scalar(sa.select(Job).where(Job.status == JobStatus.QUEUED))
    assert waiting is None


async def test_a_change_after_the_report_is_shown_and_blocks_the_review(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())

    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="Seen on paper",
    )

    body = await get(docs_client)
    assert stage(body, "report")["status"] == "out_of_date"
    assert body["next_action"]["kind"] == "rerun"
    assert (await get(docs_client, f"{LM}/latest"))["report_out_of_date"] is True
    refused = await docs_client.post(f"{LM}/latest/sign-off", json={}, headers=lm())
    assert (refused.status_code, refused.json()["code"]) == (409, "out_of_date")


# --- the event log -------------------------------------------------------------------------------


async def test_the_event_log_lists_newest_first_and_pages_without_gaps(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())

    whole = await get(docs_client, EVENTS, limit=200)

    events = whole["events"]
    assert whole["next_cursor"] is None and 10 < len(events) < 200
    times = [e["at"] for e in events]
    assert times == sorted(times, reverse=True)
    actions = {e["action"] for e in events}
    assert {"lm.pipeline_requested", "lm.stage_rules", "lm.stage_report"} <= actions
    assert {"agent.writer", "calculation.lm_recommendation"} <= actions

    walked: list[dict[str, Any]] = []
    cursor = None
    for _ in range(len(events)):
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        page = await get(docs_client, EVENTS, **params)
        walked += page["events"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert walked == events


async def test_the_event_log_holds_no_document_text_or_reasons(
    docs_client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())
    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="Zebra crossing remark",
    )

    events = (await get(docs_client, EVENTS, limit=200))["events"]

    text = json.dumps(events)
    for secret in ("Zebra", "Angela", "Whitfield", "16,310.00", "5160.00", "hours"):
        assert secret not in text, secret
    for letter_line in DATA["documents"]:
        if letter_line.get("doc_type") == "hardship_letter":
            for value in letter_line["facts"].values():
                if isinstance(value, str) and len(value) > 20:
                    assert value not in text


@pytest.mark.parametrize("params", [{"cursor": "bm9wZQ=="}, {"cursor": "!!"}, {"limit": 0}])
async def test_a_bad_cursor_or_limit_is_a_422(
    docs_client: httpx.AsyncClient, session: AsyncSession, params: dict[str, Any]
) -> None:
    await angela_case(session)

    response = await docs_client.get(EVENTS, headers=lm(), params=params)

    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
