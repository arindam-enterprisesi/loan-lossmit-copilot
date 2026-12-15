"""One whole run on Angela, looked at from the end (task T104): every figure and citation in the
report and the drafts can be traced (SC-004), every person and system action is in the case log
(SC-011), nothing produced uses a decision word (SC-005) and no log holds document or borrower text.

The models are fakes; everything else is the real code. The run: a request is recorded, the
pipeline pauses and is confirmed, the report is written, annotated and signed off, and the three
communications are drafted, reviewed and released, one of them after its hold is overridden.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.common.guardrails import blocked_words
from app.agents.config import get_agents_config
from app.db.base import Base
from app.db.models import (
    AgentRun,
    AgentToolCall,
    AnalysisRun,
    AuditEvent,
    Case,
    Document,
    Line,
    Report,
)
from app.llm.checks import check_figures, numbers_in
from app.rag.store import get_rag_store
from app.services import case_log
from app.services.draft_templates import get_communications
from tests.db.conftest import FakeQueue
from tests.db.lm_pipeline_helpers import (
    ALL_ITEMS,
    ANGELA,
    Fakes,
    angela_case,
    reports,
    run_pass,
)
from tests.db.test_compliance_clock_api import CLOCK, RELEASE, item, override, record
from tests.db.test_drafts_api import (
    MISSING,
    STATUS,
    SUMMARY,
    act,
    as_the_reader_leaves_them,
    draft,
    edit,
    get,
    lm,
)
from tests.db.test_lm_agentic import draft as writer_draft
from tests.db.test_lm_agentic import lm_fake
from tests.db.test_lm_pipeline_api import CONFIRMATIONS, EVENTS, LM, PIPELINE
from tests.db.test_second_review_api import SIGN_OFF

Factory = async_sessionmaker[AsyncSession]
LENDER_VIEW = (
    "Foreclosure is a loss of 16,310.00 under illustrative settings. "
    "Modification costs 13,893.00, a difference of 2,417.00."
)
EDIT = "Please send every page of the statement."
NOTE = "Seen beside the file."
PASSAGE = re.compile(r"\b(?:reg-x|sample-investor)[\w\-]*(?:\.[\w\-]+)+")
# A section of Regulation X written as a lawyer cites it ("12 CFR 1024.41(b)"): not a figure.
SECTION = re.compile(r"(?:12 CFR |§ ?)?\b1024\.(\d+)(?:\(([a-z])\))?(?:\(\w+\))*")
# Tables that hold what is being traced, or the trail itself: never a source of a figure.
OUTPUTS = {
    "reports",
    "findings",
    "drafts",
    "draft_versions",
    "agent_runs",
    "agent_tool_calls",
    "audit_events",
    "report_annotations",
    "agent_checkpoints",
    "agent_checkpoint_writes",
    "jobs",
}


@dataclass
class FullRun:
    report: Report
    drafts: dict[str, dict[str, Any]]
    messages: list[Any] = field(default_factory=list)  # API bodies, refusals included


async def full_run(
    client: httpx.AsyncClient, session: AsyncSession, factory: Factory, queue: FakeQueue
) -> FullRun:
    await angela_case(session)
    await as_the_reader_leaves_them(session)
    await record(client, "application_received", "2026-10-14")
    model = lm_fake(drafts=[writer_draft(lender_view=LENDER_VIEW)])
    fakes = Fakes(model=model)
    await run_pass(session, factory, fakes)  # to the confirmation pause
    confirmed = await client.put(CONFIRMATIONS, json={i: {} for i in ALL_ITEMS}, headers=lm())
    assert confirmed.status_code == 200, confirmed.text
    job = await run_pass(session, factory, fakes)  # the pass the confirmations resumed
    assert job.error is None, job.error

    noted = await client.post(
        f"{LM}/latest/annotations", headers=lm(), json={"section": "options", "text": NOTE}
    )
    assert noted.status_code in (200, 201), noted.text
    signed = await client.post(SIGN_OFF, headers=lm(), json={})
    assert signed.status_code == 201, signed.text

    messages: list[Any] = [signed.json()]
    drafts: dict[str, dict[str, Any]] = {}
    for kind in (SUMMARY, MISSING, STATUS):
        found = await draft(client, factory, queue, kind)
        version = found["version"]
        if kind == MISSING:
            early = await act(client, found, "release", version)
            assert early.status_code == 409, early.text
            messages.append(early.json())
            changed = await edit(client, found, "how_to_send", EDIT, version)
            assert changed.status_code == 200, changed.text
            version = changed.json()["version"]
        reviewed = await act(client, found, "review", version)
        assert reviewed.status_code == 200, reviewed.text
        released = await act(client, found, "release", version)
        if kind == STATUS:
            assert released.json()["code"] == "on_hold", released.text
            messages.append(released.json())
            held = item(await get(client, CLOCK))
            await override(client, held["id"], **RELEASE, reason="Letter already sent by post.")
            released = await act(client, found, "release", version)
        assert released.status_code == 200, released.text
        messages.append(released.json())
        drafts[kind] = await get(client, f"/api/v1/cases/{ANGELA}/drafts/{found['id']}")

    for path in (
        f"{LM}/latest",
        PIPELINE,
        f"{EVENTS}?limit=200",
        f"/api/v1/cases/{ANGELA}/intake",
        CLOCK,
        f"/api/v1/cases/{ANGELA}/drafts",
    ):
        messages.append(await get(client, path))
    session.expire_all()
    return FullRun((await reports(session))[-1], drafts, [*messages, *drafts.values()])


def without_citations(text: str, retrieved: set[str]) -> str:
    """The text with its passage citations taken out, each of which must have been retrieved."""
    for number, paragraph in SECTION.findall(text):
        wanted = f"reg-x-1024-{number}" + (f".{paragraph}" if paragraph else "")
        assert any(p == wanted or p.startswith(f"{wanted}.") for p in retrieved), wanted
    return PASSAGE.sub(" ", SECTION.sub(" ", text))


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for held in value.values():
            yield from strings(held)
    elif isinstance(value, list):
        for held in value:
            yield from strings(held)


async def stored_figures(session: AsyncSession) -> set[Decimal]:
    """Every figure in what the case stored as a record or a result. IDs and row times are left
    out: their digits would let an invented figure pass."""
    texts: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name in OUTPUTS:
            continue
        if table.name == "cases":
            where = table.c.id == ANGELA
        elif "case_id" in table.c:
            where = table.c.case_id == ANGELA
        else:
            continue
        columns = [c for c in table.c if not isinstance(c.type, sa.Uuid) and c.name != "created_at"]
        for row in (await session.execute(sa.select(*columns).where(where))).mappings():
            texts += [json.dumps(v, default=str) for v in row.values() if v is not None]
    return numbers_in(*texts)


async def retrieved_passages(session: AsyncSession, report: Report) -> set[str]:
    """What this run read: what its agents' tools returned, and the passages the reached options'
    conditions cite, which code reads from the guideline index."""
    refs = await session.scalars(
        sa.select(AgentToolCall.evidence_refs).where(AgentToolCall.run_id == report.run_id)
    )
    found = {ref for held in refs for ref in held}
    rows = await session.execute(
        sa.text(
            "SELECT conditions FROM waterfall_results "
            "WHERE run_id = :run AND status <> 'not_reached'"
        ),
        {"run": report.run_id},
    )
    found |= {c["passage_id"] for (held,) in rows for c in held if c.get("passage_id")}
    store = get_rag_store()
    return {p for p in found if store.passage(p) is not None}


async def test_what_a_run_produces_can_be_traced_and_decides_nothing(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
) -> None:
    run = await full_run(docs_client, session, session_factory, fake_queue)
    stored = await stored_figures(session)
    store = get_rag_store()
    cited = await retrieved_passages(session, run.report)
    passages = [f"{p.heading} {p.text}" for p in (store.passage(i) for i in cited) if p]
    stored |= numbers_in(*passages)

    sections = dict(run.report.sections)
    assert "2,417.00" in sections["lender_view"]  # the figures made it through to be traced
    scenarios = sections.pop("scenarios")
    for text in strings(sections):
        assert check_figures(without_citations(text, cited), stored) == [], text
    assert scenarios
    for scenario in scenarios:
        assert "hypothetical" in scenario["explanation"].lower()
        labelled = numbers_in(*(f"{f['value']} {f['working']}" for f in scenario["figures"]))
        assert all(f["working"] and f["ref"].startswith("what_if.") for f in scenario["figures"])
        assert check_figures(scenario["explanation"], stored | labelled) == []

    templates = get_communications().templates
    for kind, found in run.drafts.items():
        assert found["check_results"] == [], kind
        template = next(t.template for k, t in templates.items() if k.value == found["type"])
        for section in found["sections"]:
            wanted = template.section(section["id"])
            assert wanted is not None
            fixed = numbers_in(wanted.text or "", wanted.title)
            text = without_citations(section["text"], cited)
            assert check_figures(text, stored | fixed) == [], (kind, section["id"])

    # Every citation was retrieved in the run (SC-004).
    named = {r["passage_id"] for r in run.report.sections["guideline_references"]}
    named |= {p for o in run.report.sections["options"] for p in o["passage_ids"]}
    named |= {p for text in strings(run.report.sections) for p in PASSAGE.findall(text)}
    named |= {
        p for d in run.drafts.values() for s in d["sections"] for p in PASSAGE.findall(s["text"])
    }
    assert named and named <= cited, named - cited

    # Nothing produced, refusals included, uses a decision word (SC-005).
    extra = get_agents_config().extra_blocked_words
    written = [*strings(run.report.sections), *strings(run.messages)]
    assert [text for text in written if blocked_words(text, extra)] == []


async def test_a_run_records_every_action_and_logs_no_document_or_borrower_text(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    await full_run(docs_client, session, session_factory, fake_queue)

    events: list[case_log.LogEvent] = []
    cursor: str | None = None
    while True:
        page, cursor = await case_log.page(session, ANGELA, cursor=cursor, limit=100)
        events += page
        if cursor is None:
            break

    held = 0
    for model in (AuditEvent, AgentRun, AgentToolCall, AnalysisRun):
        query = sa.select(sa.func.count()).select_from(model).where(model.case_id == ANGELA)
        held += int(await session.scalar(query) or 0)
    assert len(events) == held
    assert all(e.at and e.role and e.action and e.summary for e in events)
    # No person acted on something the case log cannot see.
    elsewhere = await session.scalars(
        sa.select(AuditEvent.action).where(
            AuditEvent.case_id.is_(None), AuditEvent.actor_id.is_not(None)
        )
    )
    assert list(elsewhere) == []

    actions = {e.action for e in events}
    people = {
        "lm.event_recorded",
        "lm.pipeline_requested",
        "hardship.confirmed",
        "lm.pipeline_resume_requested",
        "lm.report_annotated",
        "lm.draft_requested",
        "lm.draft_edited",
        "lm.draft_reviewed",
        "lm.draft_released",
        "lm.timing_hold_overridden",
    }
    system = {
        "lm.stage_intake",
        "lm.stage_documents",
        "lm.stage_hardship_reading",
        "lm.stage_budget",
        "lm.stage_confirmation",
        "lm.stage_rules",
        "lm.stage_research",
        "lm.stage_report",
        "lm.budget_labelled",
        "lm.rules_evaluated",
        "lm.timing_computed",
        "lm.draft_generated",
        "lm.pipeline_ended",
        "agent.writer",
        "agent.critic",
        "calculation.lm_pipeline",
        "calculation.lm_recommendation",
        "calculation.lm_communication",
    }
    assert people | system <= actions, (people | system) - actions
    assert any("sign" in a for a in actions), sorted(actions)
    assert all(e.actor_id for e in events if e.action in people)

    # And the logs of that run hold IDs and counts, never document or borrower text.
    lines = await session.scalars(
        sa.select(Line.text)
        .join(Document, Document.id == Line.document_id)
        .where(Document.case_id == ANGELA)
    )
    case = await session.get(Case, ANGELA)
    assert case is not None
    private = {" ".join(t.split()) for t in lines if len(t.split()) >= 4}
    private |= {*case.borrower_names, EDIT, NOTE, "Letter already sent by post."}
    own = [r for r in caplog.records if r.name.startswith("app")]
    logged = " ".join(
        " ".join(f"{r.getMessage()} {json.dumps(r.__dict__, default=str)}".split()) for r in own
    )
    assert own and len(private) > 10
    assert [text for text in private if text in logged] == []


def test_the_trace_would_see_a_section_cited_but_never_retrieved() -> None:
    read = {"reg-x-1024-41.b"}

    assert without_citations("See 12 CFR 1024.41(b)(2).", read).split() == ["See", "."]
    with pytest.raises(AssertionError):
        without_citations("See 12 CFR 1024.41(f).", read)


def test_the_trace_would_see_an_invented_figure() -> None:
    known = numbers_in("16310.000000", str(uuid.UUID(int=0)))

    assert check_figures("A loss of 16,310.00, or 99,999.00.", known) == ["99,999.00"]
