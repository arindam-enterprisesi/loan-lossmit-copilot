"""The compliance clock over HTTP (task T083, spec 002 story 5 scenarios 1 to 5): dates computed by
code, shown against the case's date, holds on a release and a sign-off, and overrides with a reason.
Nothing here calls a real model.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import DraftType, Role, TimingStep
from app.db.models import AuditEvent, TimingAction, TimingItem
from app.services import timing_runs
from app.services.timing_runs import HoldSpec, LoadedTimingConfig
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.lm_pipeline_helpers import (
    ANGELA,
    SPECIALIST_ID,
    Fakes,
    angela_case,
    count,
    run_pass,
    statuses,
    to_the_end,
)
from tests.db.test_drafts_api import (
    MISSING,
    STATUS,
    act,
    as_the_reader_leaves_them,
    draft,
)
from tests.db.test_lm_pipeline_api import EVENTS

CASE = f"/api/v1/cases/{ANGELA}"
CLOCK = f"{CASE}/compliance-clock"
EVENTS_IN = f"{CASE}/events"
SIGN_OFF = f"{CASE}/lm-recommendation/latest/sign-off"
ACKNOWLEDGE = "acknowledge_application"
REFERRAL = "referral_not_before_limit"
Factory = async_sessionmaker[AsyncSession]


def lm() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


def use_settings(monkeypatch: pytest.MonkeyPatch, **rule_changes: Any) -> None:
    """The shipped settings with the acknowledgment rule changed, or with ``rules`` replaced."""
    shipped = timing_runs.load_timing_config()
    config = shipped.config
    if "rules" in rule_changes:
        config = config.model_copy(update={"rules": rule_changes["rules"]})
    else:
        first = config.rules[0].model_copy(update=rule_changes)
        config = config.model_copy(update={"rules": [first, *config.rules[1:]]})
    changed = LoadedTimingConfig(config, f"test-{sorted(rule_changes)}")
    monkeypatch.setattr(timing_runs, "get_timing_config", lambda: changed)


async def clock(client: httpx.AsyncClient, role: Role = Role.LOSS_MITIGATION) -> dict[str, Any]:
    response = await client.get(CLOCK, headers=auth_headers(role))
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def item(found: dict[str, Any], rule: str = ACKNOWLEDGE) -> dict[str, Any]:
    return next(i for i in found["items"] if i["rule_id"] == rule)


async def record(client: httpx.AsyncClient, kind: str, day: str, **body: Any) -> dict[str, Any]:
    response = await client.post(
        EVENTS_IN, headers=lm(), json={"kind": kind, "event_date": day, **body}
    )
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


async def override(
    client: httpx.AsyncClient, item_id: str, role: Role = Role.LOSS_MITIGATION, **body: Any
) -> httpx.Response:
    return await client.post(
        f"{CLOCK}/items/{item_id}/hold-override", headers=auth_headers(role), json=body
    )


async def dealt_with(client: httpx.AsyncClient, item_id: str, reason: str) -> httpx.Response:
    return await client.post(
        f"{CLOCK}/items/{item_id}/dealt-with", headers=lm(), json={"reason": reason}
    )


RELEASE = {"step": "release", "draft_type": "borrower_status_update"}


async def test_a_recorded_request_gives_a_cited_date_judged_against_the_case_date(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    before = await clock(client)
    assert before["date_in_use"] == "2026-10-16"
    assert before["date_source"] == "reference_date"
    assert before["notice"] == "Not legal advice; confirm with your compliance team."
    assert before["message"] is None
    assert [(i["status"], i["due_date"]) for i in before["items"]] == [("not_computed", None)] * 3

    await record(client, "application_received", "2026-10-14")
    await record(client, "earliest_unpaid_due_date", "2026-08-01")
    found = await clock(client)

    acknowledge = item(found)
    assert (acknowledge["due_date"], acknowledge["status"]) == ("2026-10-21", "open")
    assert acknowledge["passage_id"] == "reg-x-1024-41.b"
    assert acknowledge["label"] == "illustrative"
    assert "2026-10-15" in acknowledge["working"]
    assert acknowledge["facts_to_check"] == ["Check whether a sale is scheduled."]
    assert acknowledge["holds"] == [{**RELEASE, "overridden": False}]
    assert item(found, REFERRAL)["due_date"] == "2026-11-29"
    assert item(found, REFERRAL)["holds"] == []
    assert item(found, "evaluate_complete_application")["status"] == "not_computed"
    # Reading again stores nothing new.
    stored = await count(session, TimingItem)
    assert (await clock(client))["items"] == found["items"]
    assert await count(session, TimingItem) == stored
    assert (await clock(client, Role.ADMIN))["items"] == found["items"]


async def test_without_a_case_date_today_is_in_use(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session, profile=False)

    assert (await clock(client))["date_source"] == "today"


async def test_with_no_rules_configured_no_date_is_shown(
    client: httpx.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await angela_case(session)
    use_settings(monkeypatch, rules=[])

    found = await clock(client)

    assert found["items"] == []
    assert found["message"] == "No timing rules are configured, so no date is shown."


async def test_a_release_is_held_until_an_override_with_a_reason(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    await record(docs_client, "application_received", "2026-10-14")
    await to_the_end(session, session_factory, Fakes())
    # Analysis, research, report and drafting all ran with the item open.
    assert set((await statuses(session)).values()) == {"done"}
    update = await draft(docs_client, session_factory, fake_queue, STATUS)
    request = await draft(docs_client, session_factory, fake_queue, MISSING)
    assert update["release_blockers"] == ["not_reviewed", "on_hold"]
    assert "on_hold" not in request["release_blockers"]
    assert (await act(docs_client, update, "review", 1)).status_code == 200

    refused = await act(docs_client, update, "release", 1)

    assert (refused.status_code, refused.json()["code"]) == (409, "on_hold")
    assert "Acknowledge receipt" in refused.json()["message"]
    [held] = refused.json()["details"]["items"]
    acknowledge = item(await clock(docs_client))
    assert held["item_id"] == acknowledge["id"]
    pipeline = (await docs_client.get(f"{CASE}/lm-pipeline", headers=lm())).json()
    message = pipeline["next_action"]["message"]
    assert "Held: the release of the borrower status update" in message

    for body, status, code in (
        ({**RELEASE, "reason": "  "}, 422, "reason_required"),
        ({"step": "sign_off", "reason": "x"}, 422, "not_held"),
        ({"step": "release", "draft_type": "case_summary", "reason": "x"}, 422, "not_held"),
    ):
        response = await override(docs_client, acknowledge["id"], **body)
        assert (response.status_code, response.json()["code"]) == (status, code)
    for role, status in ((Role.ADMIN, 403), (Role.UNDERWRITER, 404)):
        response = await override(docs_client, acknowledge["id"], role, **RELEASE, reason="x")
        assert response.status_code == status

    done = await override(docs_client, acknowledge["id"], **RELEASE, reason="Letter sent by post.")

    assert done.status_code == 201, done.text
    shown = item(done.json())
    assert shown["holds"] == [{**RELEASE, "overridden": True}]
    [action] = shown["actions"]
    assert (action["kind"], action["reason"]) == ("hold_override", "Letter sent by post.")
    assert action["by"]["id"] == str(SPECIALIST_ID)
    again = await override(docs_client, acknowledge["id"], **RELEASE, reason="x")
    assert (again.status_code, again.json()["code"]) == (409, "already_recorded")
    assert (await act(docs_client, update, "release", 1)).status_code == 200
    # Still visible, and in the case log without the reason's words.
    assert item(await clock(docs_client))["actions"] == shown["actions"]
    log = (await docs_client.get(EVENTS, headers=lm())).json()["events"]
    [logged] = [e for e in log if e["action"] == "lm.timing_hold_overridden"]
    assert "release" in logged["summary"] and "Letter" not in logged["summary"]


async def test_a_sign_off_is_held_and_a_new_date_needs_a_new_override(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_settings(monkeypatch, holds=[HoldSpec(step=TimingStep.SIGN_OFF)])
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    first = await record(docs_client, "application_received", "2026-10-14")
    await to_the_end(session, session_factory, Fakes())

    refused = await docs_client.post(SIGN_OFF, headers=lm(), json={})

    assert (refused.status_code, refused.json()["code"]) == (409, "on_hold")
    acknowledge = item(await clock(docs_client))
    assert refused.json()["details"]["items"][0]["item_id"] == acknowledge["id"]
    await override(docs_client, acknowledge["id"], step="sign_off", reason="Reviewed early.")

    [event] = first["events"]
    await record(
        docs_client,
        "application_received",
        "2026-10-13",
        corrects=event["id"],
        reason="Typed wrongly",
    )
    fresh = item(await clock(docs_client))
    assert fresh["id"] != acknowledge["id"] and fresh["due_date"] == "2026-10-20"
    assert fresh["actions"] == [] and fresh["holds"][0]["overridden"] is False
    old = await override(docs_client, acknowledge["id"], step="sign_off", reason="x")
    assert (old.status_code, old.json()["code"]) == (409, "stale_item")
    assert await count(session, TimingAction) == 1  # the earlier override stays


async def test_a_sign_off_goes_through_once_its_hold_is_overridden(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_settings(monkeypatch, holds=[HoldSpec(step=TimingStep.SIGN_OFF)])
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    await to_the_end(session, session_factory, Fakes())
    await record(docs_client, "application_received", "2026-10-14")
    await run_pass(session, session_factory, Fakes())
    acknowledge = item(await clock(docs_client))
    await override(docs_client, acknowledge["id"], step="sign_off", reason="Reviewed early.")

    signed = await docs_client.post(SIGN_OFF, headers=lm(), json={})

    assert signed.status_code == 201, signed.text


async def test_marking_an_item_dealt_with_ends_its_hold_and_is_audited(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    await record(client, "application_received", "2026-10-14")
    acknowledge = item(await clock(client))
    blank = await dealt_with(client, acknowledge["id"], " ")
    assert (blank.status_code, blank.json()["code"]) == (422, "reason_required")
    held = await timing_runs.holds(
        session, ANGELA, TimingStep.RELEASE, DraftType.BORROWER_STATUS_UPDATE
    )
    assert [str(h.item.id) for h in held] == [acknowledge["id"]]

    done = await dealt_with(client, acknowledge["id"], "Acknowledged by letter.")

    assert done.status_code == 201, done.text
    assert item(done.json())["status"] == "dealt_with"
    assert not await timing_runs.holds(
        session, ANGELA, TimingStep.RELEASE, DraftType.BORROWER_STATUS_UPDATE
    )
    again = await dealt_with(client, acknowledge["id"], "x")
    assert (again.status_code, again.json()["code"]) == (409, "already_recorded")
    actions = (
        await session.execute(
            sa.select(AuditEvent.action, AuditEvent.actor_id).where(
                AuditEvent.case_id == ANGELA, AuditEvent.action.like("lm.timing%")
            )
        )
    ).all()
    assert ("lm.timing_dealt_with", SPECIALIST_ID) in actions
    assert ("lm.timing_computed", None) in actions


async def test_an_unknown_item_and_a_hidden_case_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)

    assert (await dealt_with(client, "not-an-id", "x")).status_code == 404
    assert (await dealt_with(client, str(SPECIALIST_ID), "x")).status_code == 404
    hidden = await client.get(CLOCK, headers=auth_headers(Role.UNDERWRITER))
    assert hidden.status_code == 404
