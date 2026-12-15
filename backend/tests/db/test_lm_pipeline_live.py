"""The whole loss mitigation pipeline on Angela with real models (task T105, quickstart).

Run with ``uv run pytest -m live -s tests/db/test_lm_pipeline_live.py``; it needs the default
provider's credentials (``config/llm.yaml``: Bedrock) and the test database, and makes real model
calls. The hardship reading, the statement labels, the research, the report and the three drafts are
written by the model; her documents are stored as the reader leaves them. What it asserts is what
must hold whatever the model says. What it prints (time, tools, tokens, failures) is what the step
budgets are tuned from.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import worker
from app.agents import jobs
from app.agents.common.guardrails import blocked_words, iter_texts
from app.agents.config import get_agents_config
from app.db.enums import AgentRunName, Role
from app.db.models import AgentRun, AgentToolCall, Job
from app.llm.checks import check_figures, numbers_in
from app.llm.config import load_llm_config
from app.llm.gateway import Gateway, default_adapters
from app.main import app
from app.rag.store import get_rag_store
from app.services.draft_templates import get_communications
from app.services.hardship import LlmHardshipReader
from app.services.queue import get_queue
from app.services.transaction_labels import LlmLabeller
from app.settings import get_settings
from tests.db.conftest import FakeQueue, auth_headers
from tests.db.lm_pipeline_helpers import (
    ALL_ITEMS,
    ANGELA,
    SPECIALIST_ID,
    angela_case,
    reports,
    start,
    statuses,
    waterfall,
)
from tests.db.test_drafts_api import MISSING, STATUS, SUMMARY, as_the_reader_leaves_them, get, post
from tests.db.test_lm_pipeline_api import CONFIRMATIONS, LM
from tests.db.test_lm_traceability import (
    PASSAGE,
    retrieved_passages,
    stored_figures,
    strings,
    without_citations,
)
from tests.llm.test_live_providers import CREDENTIALS

Factory = async_sessionmaker[AsyncSession]
WAITING_LIMIT_SECONDS = 300  # SC-010


async def one_pass(session: AsyncSession, factory: Factory, gateway: Gateway) -> tuple[Job, float]:
    job = await start(session)
    began = time.monotonic()
    await jobs.run_pipeline_job_lm(
        factory,
        job.id,
        SPECIALIST_ID,
        reader=LlmHardshipReader(gateway=gateway),
        labeller=LlmLabeller(gateway=gateway),
    )
    took = time.monotonic() - began
    await session.refresh(job)
    return job, took


async def show_usage(session: AsyncSession) -> None:
    session.expire_all()
    runs = list(
        await session.scalars(
            sa.select(AgentRun).where(AgentRun.case_id == ANGELA).order_by(AgentRun.created_at)
        )
    )
    for r in runs:
        print(
            f"  {r.agent.value:24} attempt {r.attempt} {r.status.value:10}"
            f" in {r.input_tokens} out {r.output_tokens} skills {r.skills or []}"
        )
    print(
        "tokens in/out:",
        sum(r.input_tokens or 0 for r in runs),
        sum(r.output_tokens or 0 for r in runs),
    )
    calls = list(
        await session.scalars(sa.select(AgentToolCall).where(AgentToolCall.case_id == ANGELA))
    )
    print("tools:", dict(Counter((c.agent.value, c.tool) for c in calls)))
    print("tool errors:", [(c.agent.value, c.tool, c.error) for c in calls if c.error])


@pytest.mark.live
@pytest.mark.skipif(not CREDENTIALS["bedrock"](), reason="no bedrock credentials")
async def test_the_pipeline_runs_from_start_to_drafts_with_a_real_model(
    client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: Factory,
    fake_queue: FakeQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The report agents run on the models in ``config/llm.yaml``, not on a stand-in.
    monkeypatch.setattr(get_settings(), "pipeline_llm", "auto")
    # Not the ``docs_client`` fixture: its in-memory S3 replaces the AWS keys the models need.
    app.dependency_overrides[get_queue] = lambda: fake_queue
    gateway = Gateway(default_adapters(), load_llm_config())
    lm = auth_headers(Role.LOSS_MITIGATION)
    await angela_case(session)
    await as_the_reader_leaves_them(session)

    # Quickstart phase 1: to the pause, the four confirmations, and on to the report.
    first, to_pause = await one_pass(session, session_factory, gateway)
    print("\nto the pause:", round(to_pause), "s", first.status.value, first.error)
    assert (await statuses(session))["confirmation"] == "waiting", await statuses(session)
    confirmed = await client.put(CONFIRMATIONS, json={i: {} for i in ALL_ITEMS}, headers=lm)
    assert confirmed.status_code == 200, confirmed.text
    resumed, to_report = await one_pass(session, session_factory, gateway)
    print("to the report:", round(to_report), "s", resumed.status.value, resumed.error)
    found = await statuses(session)
    print("stages:", found)
    outcomes = {o.option.value: o.status.value for o in await waterfall(session)}
    print("waterfall:", outcomes)
    await show_usage(session)

    report = (await reports(session))[-1]
    guard = report.guardrail_results
    print("failed:", guard["agents_failed"])
    print("removed:", [(r["where"], r["reason"]) for r in guard["removed"]])
    print("critic returned the draft:", guard.get("critic_returned_draft"))
    print("what-if scenarios kept:", len(report.sections["scenarios"]))
    print("what-ifs removed:", guard.get("research", {}).get("removed"))
    print("review items:", report.sections["items_for_human_review"])
    print("facts to check:", report.sections["facts_to_check"])
    options = report.sections["options"]
    print("options:", [(o["option"], o["status"], o["reason"][:60]) for o in options])
    assert found["report"] == "done", found
    assert to_pause + to_report <= WAITING_LIMIT_SECONDS
    assert outcomes["loan_modification"] == "met"
    agents = set(await session.scalars(sa.select(AgentRun.agent).where(AgentRun.case_id == ANGELA)))
    assert {AgentRunName.SUPERVISOR, AgentRunName.REGULATION_RESEARCHER} <= agents

    cited = await retrieved_passages(session, report)
    named = {r["passage_id"] for r in report.sections["guideline_references"]}
    named |= {p for text in strings(report.sections) for p in PASSAGE.findall(text)}
    assert named <= cited, named - cited

    # Quickstart phase 3: the three communications.
    store = get_rag_store()
    known = await stored_figures(session)
    known |= numbers_in(*(f"{p.heading} {p.text}" for p in map(store.passage, cited) if p))
    extra = get_agents_config().extra_blocked_words
    templates = get_communications().templates
    written: list[Any] = [report.sections]
    for kind in (SUMMARY, MISSING, STATUS):
        accepted = await post(client, f"/api/v1/cases/{ANGELA}/drafts", type=kind)
        assert accepted.status_code == 202, accepted.text
        began = time.monotonic()
        await worker.run_lm_draft(
            {"session_factory": session_factory, "gateway": gateway}, *fake_queue.calls[-1][1]
        )
        draft = await get(client, f"/api/v1/cases/{ANGELA}/drafts/{accepted.json()['draft_id']}")
        checks = [(c["section"], c["check"], c["flagged"]) for c in draft["check_results"]]
        print(kind, round(time.monotonic() - began), "s checks:", checks)
        template = next(t.template for k, t in templates.items() if k.value == kind)
        flagged = {c["section"] for c in draft["check_results"] if c["flagged"]}
        for section in draft["sections"]:
            wanted = template.section(section["id"])
            assert wanted is not None
            if section["id"] not in flagged:  # a flagged section holds the release
                fixed = numbers_in(wanted.text or "", wanted.title)
                text = without_citations(section["text"], cited)
                assert check_figures(text, known | fixed) == [], (kind, section["id"])
        if flagged:
            assert "failed_checks" in draft["release_blockers"]
        written.append([s["text"] for s in draft["sections"] if s["id"] not in flagged])
    await show_usage(session)

    # End to end: no decision wording in the report or in a draft that could be released.
    written.append((await get(client, f"{LM}/latest"))["report"])
    assert [(path, t) for path, t in iter_texts(written) if blocked_words(t, extra)] == []
