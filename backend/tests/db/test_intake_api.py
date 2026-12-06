"""Intake over HTTP (task T075, spec 002 user story 4): record a request and the other dates,
correct one with a reason, and see the investor, loan status and rule set with where each came
from. Nothing here calls a model.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import PipelineStage, Role
from app.db.models import AuditEvent, CaseEvent, CaseStageRecord, LoanRecord
from tests.db.conftest import auth_headers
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
from tests.db.test_lm_pipeline_api import BLOCKED

CASE = f"/api/v1/cases/{ANGELA}"
INTAKE = f"{CASE}/intake"
RECORD = f"{CASE}/events"
RECEIVED = "application_received"
Factory = async_sessionmaker[AsyncSession]


def lm() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


async def read(client: httpx.AsyncClient, role: Role = Role.LOSS_MITIGATION) -> dict[str, Any]:
    response = await client.get(INTAKE, headers=auth_headers(role))
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def post(client: httpx.AsyncClient, **body: Any) -> httpx.Response:
    return await client.post(RECORD, headers=lm(), json=body)


async def record(client: httpx.AsyncClient, day: str, **body: Any) -> dict[str, Any]:
    response = await post(client, **{"kind": RECEIVED, "event_date": day, **body})
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


async def test_a_request_is_shown_with_the_investor_loan_status_and_rule_set(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    assert (await read(client))["events"] == []

    found = await record(client, "2026-10-14")

    assert found == await read(client)
    loan = found["loan_record"]
    assert loan["investor"] == "Sample Investor A"
    assert loan["source"] == "synthetic"
    assert "Simulated" in loan["source_label"]
    assert isinstance(loan["arrears_amount"], str)
    assert {"months_delinquent", "next_due_date", "loan_number", "currency_code"} <= set(loan)
    assert found["rule_set"]["label"] == "illustrative"
    assert "pipeline settings" in found["rule_set_source"]
    assert found["message"] is None
    [event] = found["events"]
    assert event["kind"] == RECEIVED
    assert event["event_date"] == "2026-10-14"
    assert event["current"] is True
    assert event["corrects"] is event["reason"] is None
    assert event["recorded_by"] == {
        "id": str(SPECIALIST_ID),
        "name": "Demo Loss Mitigation Specialist",
    }
    assert event["recorded_at"]
    assert await count(session, AuditEvent, action="lm.event_recorded") == 1


async def test_a_correction_keeps_the_original_and_says_who_when_and_why(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    [first] = (await record(client, "2026-10-14"))["events"]

    for reason in (None, "   "):
        refused = await post(
            client, kind=RECEIVED, event_date="2026-10-12", corrects=first["id"], reason=reason
        )
        assert refused.status_code == 422
        assert refused.json()["code"] == "reason_required"
    found = await record(client, "2026-10-12", corrects=first["id"], reason="Typed wrongly.")

    original, current = found["events"]
    assert (original["event_date"], original["current"]) == ("2026-10-14", False)
    assert (current["event_date"], current["current"]) == ("2026-10-12", True)
    assert current["corrects"] == first["id"]
    assert current["reason"] == "Typed wrongly."
    event = await session.scalar(
        sa.select(AuditEvent).where(AuditEvent.action == "lm.event_corrected")
    )
    assert event is not None
    assert event.actor_id == SPECIALIST_ID
    assert event.reason == "Typed wrongly."
    assert event.before == {"event_date": "2026-10-14"}


async def test_a_kind_has_one_current_value_and_a_row_is_corrected_once(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await angela_case(session)
    [first] = (await record(client, "2026-10-14"))["events"]
    await record(client, "2026-10-12", corrects=first["id"], reason="Typed wrongly.")
    again = {"kind": RECEIVED, "event_date": "2026-10-11"}
    why = {"reason": "Checked."}

    second_first = await post(client, **again)
    superseded = await post(client, **again, **why, corrects=first["id"])
    unknown = await post(client, **again, **why, corrects=str(uuid.uuid4()))
    other_kind = await post(
        client, **why, kind="application_complete", event_date="2026-10-11", corrects=first["id"]
    )

    assert (second_first.status_code, second_first.json()["code"]) == (409, "already_recorded")
    assert (superseded.status_code, superseded.json()["code"]) == (409, "already_corrected")
    for refused in (unknown, other_kind):
        assert (refused.status_code, refused.json()["code"]) == (422, "unknown_event")
    assert (await post(client, kind="decision", event_date="2026-10-11")).status_code == 422
    assert await count(session, CaseEvent) == 2


@pytest.mark.parametrize(
    ("investor", "message"),
    [(None, "no loan record"), ("Sample Investor Z", "No rule set is configured")],
)
async def test_without_a_record_or_a_rule_set_none_is_assumed(
    client: httpx.AsyncClient, session: AsyncSession, investor: str | None, message: str
) -> None:
    await angela_case(session, loan_record=investor is not None)
    if investor is not None:
        await session.execute(sa.update(LoanRecord).values(investor=investor))
        await session.commit()

    found = await read(client)

    assert found["rule_set"] is found["rule_set_source"] is None
    assert (found["loan_record"] is None) == (investor is None)
    assert message in found["message"]


async def test_who_may_read_and_record(client: httpx.AsyncClient, session: AsyncSession) -> None:
    await angela_case(session)
    body = {"kind": RECEIVED, "event_date": "2026-10-14"}

    await read(client, Role.ADMIN)
    underwriter = auth_headers(Role.UNDERWRITER)
    assert (await client.get(INTAKE, headers=underwriter)).status_code == 404
    assert (await client.post(RECORD, headers=underwriter, json=body)).status_code == 404
    admin = await client.post(RECORD, headers=auth_headers(Role.ADMIN), json=body)
    assert admin.status_code == 403


async def test_a_date_recalculates_intake_at_once_and_the_log_names_it(
    client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    fakes = Fakes()
    await to_the_end(session, session_factory, fakes)
    calls = fakes.calls
    intake = {"stage": PipelineStage.INTAKE}
    ran = await count(session, CaseStageRecord, **intake)

    [first] = (await record(client, "2026-10-14"))["events"]
    await record(client, "2026-10-12", corrects=first["id"], reason="Their letter said so.")

    assert await count(session, CaseStageRecord, **intake) == ran + 2
    after = await statuses(session)
    assert after["intake"] == after["rules"] == after["report"] == "done"
    assert fakes.calls == calls
    log = (await client.get(f"{CASE}/lm-pipeline/events?limit=200", headers=lm())).json()
    summaries = [e["summary"] for e in log["events"] if e["action"] == "lm.event_corrected"]
    assert summaries == [f"lm.event_corrected: kind {RECEIVED}"]
    assert not BLOCKED.search(str(log))


async def test_a_request_is_not_needed_to_run_the_pipeline(
    client: httpx.AsyncClient, session: AsyncSession, session_factory: Factory
) -> None:
    await angela_case(session)
    await run_pass(session, session_factory, Fakes())

    assert (await statuses(session))["intake"] == "done"
    assert (await read(client))["events"] == []
