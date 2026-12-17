"""The case communications over HTTP (task T062, spec 002 user story 3): draft them, check them,
edit them, mark one reviewed and record its release. The drafter is a fake; everything else is the
real code, and nothing is ever sent.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import worker
from app.db.enums import Certainty, Role, WaterfallStatus
from app.db.models import AgentRun, AuditEvent, Case, Document, ExtractionRun, Field, Job
from app.llm.types import AdapterRequest, AdapterResponse
from app.services import review_conditions
from app.services.document_config import get_document_fields
from app.services.queue import DRAFT_FUNCTION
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
from tests.db.test_agents import RoutingModel, gateway
from tests.db.test_hardship_budget_api import doc
from tests.db.test_lm_pipeline_api import BLOCKED, EVENTS

DRAFTS = f"/api/v1/cases/{ANGELA}/drafts"
NOT_SENT = "The system does not send this document."
MISSING = "missing_document_request"
SUMMARY = "case_summary"
STATUS = "borrower_status_update"
PROMISE = "Your payment will be reduced."
GOOD = {
    "why_needed": "We need the listed bank statement to review the request.",
    "how_to_send": "Please send complete, readable copies with every page included.",
    "next_steps": "A person will review the request once the listed items are received.",
    "overview": "A person should look at the open items next.",
    "compliance_notes": "Check each listed point against the case facts.",
}
Factory = async_sessionmaker[AsyncSession]


class Drafter(RoutingModel):
    """Writes each asked-for section. ``texts`` queues a section's replies; the last one repeats."""

    def __init__(self, texts: dict[str, list[str]] | None = None, down: bool = False) -> None:
        super().__init__([{}])
        self.texts = texts or {}
        self.down = down

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        self.requests.append(request)
        if self.down:
            raise RuntimeError("down")
        user = request.messages[0].content
        asked = re.findall(r"^- (\w+) \|", user.split("<sections>")[1], re.M)
        sections = []
        for name in asked:
            queued = self.texts.get(name)
            text = GOOD[name]
            if queued:
                text = queued.pop(0) if len(queued) > 1 else queued[0]
            sections.append({"id": name, "text": text})
        return AdapterResponse(
            text=json.dumps({"sections": sections}), input_tokens=9, output_tokens=9
        )


def lm() -> dict[str, str]:
    return auth_headers(Role.LOSS_MITIGATION)


async def get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path, headers=lm())
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def post(client: httpx.AsyncClient, path: str, **body: Any) -> httpx.Response:
    return await client.post(path, headers=lm(), json=body or None)


async def work(factory: Factory, queue: FakeQueue, model: Drafter) -> None:
    """Do the newest queued drafting job as the worker would."""
    function, args, _ = queue.calls[-1]
    assert function == DRAFT_FUNCTION
    await worker.run_lm_draft({"session_factory": factory, "gateway": gateway(model)}, *args)


async def draft(
    client: httpx.AsyncClient,
    factory: Factory,
    queue: FakeQueue,
    kind: str,
    model: Drafter | None = None,
) -> dict[str, Any]:
    accepted = await post(client, DRAFTS, type=kind)
    assert accepted.status_code == 202, accepted.text
    await work(factory, queue, model or Drafter())
    return await get(client, f"{DRAFTS}/{accepted.json()['draft_id']}")


async def edit(
    client: httpx.AsyncClient, found: dict[str, Any], section: str, text: str, version: int
) -> httpx.Response:
    return await client.patch(
        f"{DRAFTS}/{found['id']}/sections/{section}",
        headers=lm(),
        json={"text": text, "version": version},
    )


async def act(
    client: httpx.AsyncClient, found: dict[str, Any], action: str, version: int
) -> httpx.Response:
    return await post(client, f"{DRAFTS}/{found['id']}/{action}", version=version)


def text_of(found: dict[str, Any], section: str) -> str:
    return next(s["text"] for s in found["sections"] if s["id"] == section)


async def before_the_report(session: AsyncSession, factory: Factory) -> None:
    """Angela's case as far as the confirmation pause: completeness has run, there is no report."""
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    await run_pass(session, factory, Fakes())


async def as_the_reader_leaves_them(session: AsyncSession) -> None:
    """What completeness needs and the shared seeding leaves out: each document's owner, the pay
    stubs' periods and the application's signature date."""
    found = await session.scalars(
        sa.select(Document).where(Document.case_id == ANGELA).order_by(Document.created_at)
    )
    documents = list(found)
    stubs = [d for d in documents if d.doc_type == "pay_stub"]
    for document, stub in zip(stubs, doc("pay_stub"), strict=True):
        document.period_start = date.fromisoformat(stub["facts"]["period_start"])
        document.period_end = date.fromisoformat(stub["facts"]["period_end"])
    fields_of = get_document_fields().types
    for document in documents:
        if fields_of[document.doc_type].borrower_field:  # only where the reader reads an owner
            document.borrower = "Angela Whitfield"
        if document.doc_type == "mortgage_assistance_application":
            run = await session.scalar(
                sa.select(ExtractionRun.id).where(ExtractionRun.document_id == document.id)
            )
            signed = doc("mortgage_assistance_application")[0]["facts"]["signed_date"]
            session.add(
                Field(
                    document_id=document.id,
                    run_id=run,
                    name="signed_date",
                    value=signed,
                    normalized_value=signed,
                    original_value=signed,
                    certainty=Certainty.HIGH,
                    line_refs=["p3-L1"],
                )
            )
    await session.commit()


# --- the missing-document request ----------------------------------------------------------------


async def test_the_missing_document_request_needs_no_report_and_lists_angelas_one_item(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    listed = await get(docs_client, DRAFTS)
    available = {t["type"]: (t["available"], t["reason"]) for t in listed["types"]}
    assert available == {
        SUMMARY: (False, "The case has no report yet."),
        MISSING: (True, None),
        STATUS: (False, "The case has no report yet."),
    }
    assert listed["drafts"] == [] and listed["notice"] == NOT_SENT
    for kind in (SUMMARY, STATUS):
        refused = await post(docs_client, DRAFTS, type=kind)
        assert (refused.status_code, refused.json()["code"]) == (409, "not_available_yet")

    first = await post(docs_client, DRAFTS, type=MISSING)
    again = await post(docs_client, DRAFTS, type=MISSING)
    assert first.status_code == again.status_code == 202
    assert first.json() == again.json()  # one writing at a time
    job = first.json()["job"]
    assert job["kind"] == f"lm_draft_{MISSING}" and job["status"] == "queued"
    draft_id = first.json()["draft_id"]
    assert fake_queue.calls[-1][1] == (job["id"], str(SPECIALIST_ID), draft_id, None)
    waiting = await get(docs_client, f"{DRAFTS}/{draft_id}")
    assert (waiting["state"], waiting["writing"], waiting["version"]) == ("writing", True, None)

    model = Drafter()
    await work(session_factory, fake_queue, model)
    found = await get(docs_client, f"{DRAFTS}/{draft_id}")

    assert (found["state"], found["version"], found["out_of_date"]) == ("draft", 1, False)
    assert found["borrower_facing"] is True and found["check_results"] == []
    assert found["release_blockers"] == ["not_reviewed"] and found["notice"] == NOT_SENT
    outstanding = text_of(found, "outstanding").splitlines()
    assert len(outstanding) == 1
    assert outstanding[0].startswith("- ") and "Missing: August 2026." in outstanding[0]
    assert text_of(found, "greeting") == "Dear Angela Whitfield,"
    assert text_of(found, "why_needed") == GOOD["why_needed"]
    editable = {s["id"] for s in found["sections"] if s["editable"]}
    assert editable == {"why_needed", "how_to_send"}
    assert len(model.requests) == 1 and BLOCKED.search(json.dumps(found)) is None
    drafter = AgentRun.agent == "communications_drafter"
    logged = await session.scalar(sa.select(AgentRun).where(drafter))
    assert logged is not None and logged.skills


# --- checks --------------------------------------------------------------------------------------


async def test_a_failing_section_is_written_once_more_and_then_flagged(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    scored: list[tuple[str, dict[str, float]]],
) -> None:
    await before_the_report(session, session_factory)
    model = Drafter({"why_needed": [PROMISE]})
    found = await draft(docs_client, session_factory, fake_queue, MISSING, model)

    assert len(model.requests) == 2
    second = model.requests[1].messages[0].content
    assert "promise" in second and "- how_to_send |" not in second  # only the failing one
    assert [(c["section"], c["check"], c["regenerated"], c["flagged"]) for c in
            found["check_results"]] == [("why_needed", "promise", True, True)]  # fmt: skip

    assert (await act(docs_client, found, "review", 1)).status_code == 200
    refused = await act(docs_client, found, "release", 1)
    assert (refused.status_code, refused.json()["code"]) == (409, "failed_checks")
    assert [s for n, s in scored if n == "work.draft"] == [
        {"checks_removed": 1, "decision_wording": 0, "unverified_figures": 0, "agent_failed": 0}
    ]


async def test_a_section_that_passes_the_second_time_is_noted_but_not_flagged(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    scored: list[tuple[str, dict[str, float]]],
) -> None:
    await before_the_report(session, session_factory)
    model = Drafter({"why_needed": ["Send 7 statements.", GOOD["why_needed"]]})
    found = await draft(docs_client, session_factory, fake_queue, MISSING, model)

    assert text_of(found, "why_needed") == GOOD["why_needed"]
    assert [(c["check"], c["regenerated"], c["flagged"]) for c in found["check_results"]] == [
        ("unmatched_figure", True, False)
    ]
    assert found["release_blockers"] == ["not_reviewed"]
    assert [s["unverified_figures"] for n, s in scored if n == "work.draft"] == [1]


async def test_with_no_drafter_the_free_sections_read_not_available_and_hold_the_release(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    scored: list[tuple[str, dict[str, float]]],
) -> None:
    await before_the_report(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING, Drafter(down=True))

    assert text_of(found, "why_needed") == text_of(found, "how_to_send") == "not available"
    assert "Missing: August 2026." in text_of(found, "outstanding")  # code's part is there
    assert {c["check"] for c in found["check_results"]} == {"not_written"}
    assert found["release_blockers"] == ["not_reviewed", "failed_checks"]
    assert [s["agent_failed"] for n, s in scored if n == "work.draft"] == [1]


# --- edit, review, release -----------------------------------------------------------------------


async def test_edits_are_new_versions_checked_again_and_a_release_covers_one_version(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING)
    early = await act(docs_client, found, "release", 1)
    assert (early.status_code, early.json()["code"]) == (409, "not_reviewed")

    fixed = await edit(docs_client, found, "disclosures", "None.", 1)
    assert (fixed.status_code, fixed.json()["code"]) == (422, "fixed_section")
    unknown = await edit(docs_client, found, "postscript", "Hello.", 1)
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")

    bad = await edit(docs_client, found, "how_to_send", "Ask us about forbearance.", 1)
    assert bad.status_code == 200, bad.text
    assert bad.json()["version"] == 2
    assert [(c["section"], c["check"], c["flagged"]) for c in bad.json()["check_results"]] == [
        ("how_to_send", "option_named", True)
    ]
    stale = await edit(docs_client, found, "how_to_send", "Send every page.", 1)
    assert (stale.status_code, stale.json()["code"]) == (409, "edit_conflict")
    good = (await edit(docs_client, found, "how_to_send", "Send every page.", 2)).json()
    assert good["version"] == 3 and good["check_results"] == []
    assert [v["origin"] for v in good["history"]] == ["generated", "edited", "edited"]
    assert good["history"][2]["by"] == str(SPECIALIST_ID)

    old = await act(docs_client, found, "review", 2)
    assert (old.status_code, old.json()["code"]) == (409, "edit_conflict")
    reviewed = (await act(docs_client, found, "review", 3)).json()
    assert reviewed["state"] == "reviewed" and reviewed["release_blockers"] == []
    queued = len(fake_queue.calls)
    released = await act(docs_client, found, "release", 3)
    assert released.status_code == 200, released.text
    body = released.json()
    assert body["notice"] == NOT_SENT and body["draft"]["state"] == "released"
    assert body["copy_text"].startswith("Dear Angela Whitfield,\n\n")
    assert "What we still need\n- " in body["copy_text"] and "Send every page." in body["copy_text"]
    record = body["draft"]["actions"][-1]
    assert (record["kind"], record["version"], record["current"]) == ("released", 3, True)
    assert record["by"] == str(SPECIALIST_ID) and record["at"]
    assert len(fake_queue.calls) == queued  # a release sends nothing and queues nothing

    after = (await edit(docs_client, found, "how_to_send", "Send all pages.", 3)).json()
    assert after["state"] == "draft" and after["release_blockers"] == ["not_reviewed"]
    assert all(a["current"] is False for a in after["actions"])

    actions = list(
        await session.scalars(sa.select(AuditEvent.action).where(AuditEvent.entity_type == "draft"))
    )
    assert {
        "lm.draft_requested",
        "lm.draft_generated",
        "lm.draft_edited",
        "lm.draft_reviewed",
        "lm.draft_released",
    } <= set(actions)
    log = json.dumps(await get(docs_client, f"{EVENTS}?limit=200"))
    assert "lm.draft_released" in log and "Send every page" not in log


async def test_changed_facts_end_what_a_release_covers(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING)
    await act(docs_client, found, "review", 1)
    assert (await act(docs_client, found, "release", 1)).status_code == 200

    case = await session.get(Case, ANGELA)
    assert case is not None
    case.borrower_names = ["Angela M. Whitfield"]
    await session.commit()

    changed = await get(docs_client, f"{DRAFTS}/{found['id']}")
    assert changed["out_of_date"] is True and changed["release_blockers"] == ["out_of_date"]
    assert [a["current"] for a in changed["actions"]] == [False, False]
    refused = await act(docs_client, found, "release", 1)
    assert (refused.status_code, refused.json()["code"]) == (409, "out_of_date")

    again = await draft(docs_client, session_factory, fake_queue, MISSING)
    assert again["id"] == found["id"] and again["version"] == 2
    assert text_of(again, "greeting") == "Dear Angela M. Whitfield,"
    assert again["out_of_date"] is False and again["history"][1]["origin"] == "regenerated"


async def test_one_section_is_drafted_again_and_the_others_keep_their_text(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING)
    await edit(docs_client, found, "how_to_send", "Send every page.", 1)
    path = f"{DRAFTS}/{found['id']}/sections/why_needed/regenerate"

    fixed = await post(docs_client, f"{DRAFTS}/{found['id']}/sections/contact/regenerate")
    assert (fixed.status_code, fixed.json()["code"]) == (422, "fixed_section")
    accepted = await post(docs_client, path)
    assert accepted.status_code == 202, accepted.text
    busy = await edit(docs_client, found, "how_to_send", "Send all pages.", 2)
    assert (busy.status_code, busy.json()["code"]) == (409, "edit_conflict")
    model = Drafter({"why_needed": ["The statement completes the two months asked for."]})
    await work(session_factory, fake_queue, model)

    done = await get(docs_client, f"{DRAFTS}/{found['id']}")
    assert done["version"] == 3 and done["history"][2]["origin"] == "regenerated"
    assert text_of(done, "why_needed").startswith("The statement completes")
    assert text_of(done, "how_to_send") == "Send every page."
    assert "- how_to_send |" not in model.requests[0].messages[0].content

    await post(docs_client, path)
    await work(session_factory, fake_queue, Drafter(down=True))
    unchanged = await get(docs_client, f"{DRAFTS}/{found['id']}")
    assert unchanged["version"] == 3 and unchanged["job"]["status"] == "failed"
    assert "unchanged" in unchanged["job"]["error"]


# --- what rests on the report --------------------------------------------------------------------


@pytest.mark.parametrize("kind", [SUMMARY, STATUS])
async def test_a_draft_resting_on_the_report_is_out_of_date_while_the_report_is(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    kind: str,
) -> None:
    await angela_case(session)
    await to_the_end(session, session_factory, Fakes())
    found = await draft(docs_client, session_factory, fake_queue, kind)
    assert (found["out_of_date"], found["check_results"]) == (False, [])
    assert BLOCKED.search(json.dumps(found)) is None
    if kind == STATUS:
        assert text_of(found, "status") == "Your request for mortgage assistance is under review."
        written = json.dumps(found["sections"]).lower()
        for hidden in ("forbearance", "modification", "short sale", "investor", "foreclosure"):
            assert hidden not in written, hidden
    else:
        assert "Foreclosure loss: 16,310.00" in text_of(found, "lender_view")
        assert "Loan modification: met" in text_of(found, "options")
    await act(docs_client, found, "review", 1)
    assert (await act(docs_client, found, "release", 1)).status_code == 200

    await review_conditions.override_condition(
        session,
        SPECIALIST,
        ANGELA,
        "forbearance.hardship_temporary",
        status=WaterfallStatus.MET,
        reason="Seen on paper",
    )

    changed = await get(docs_client, f"{DRAFTS}/{found['id']}")
    assert changed["out_of_date"] is True
    assert [a["current"] for a in changed["actions"] if a["kind"] == "released"] == [False]
    refused = await act(docs_client, found, "release", 1)
    assert (refused.status_code, refused.json()["code"]) == (409, "out_of_date")


# --- who may -------------------------------------------------------------------------------------


async def test_the_underwriter_never_sees_a_draft_and_the_administrator_does(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    found = await draft(docs_client, session_factory, fake_queue, MISSING)
    path = f"{DRAFTS}/{found['id']}"
    underwriter, admin = auth_headers(Role.UNDERWRITER), auth_headers(Role.ADMIN)

    assert (await docs_client.get(path, headers=underwriter)).status_code == 404
    hidden = await docs_client.post(f"{path}/review", headers=underwriter, json={"version": 1})
    assert hidden.status_code == 404
    assert (await docs_client.get(path, headers=admin)).status_code == 200
    nothing = await docs_client.get(f"{DRAFTS}/{uuid.uuid4()}", headers=lm())
    assert nothing.status_code == 404


async def test_a_draft_that_cannot_be_queued_is_a_503(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    await before_the_report(session, session_factory)
    fake_queue.fail = True

    refused = await post(docs_client, DRAFTS, type=MISSING)

    assert (refused.status_code, refused.json()["code"]) == (503, "queue_unavailable")
    job = await session.scalar(sa.select(Job).where(Job.kind == f"lm_draft_{MISSING}"))
    assert job is not None and job.status == "failed"
