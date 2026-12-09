"""The personal loan underwriting copilot: a Supervisor plans, sub-agents search the credit policy
and try other loan terms, a Writer drafts, a Critic and code check. A scripted model stands in.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.jobs import run_agents_job
from app.agents.personal_loan import run_pl_underwriting, without_counts
from app.agents.pl_case import policy_store
from app.db.enums import JobStatus, ReportKind
from app.db.models import AgentRun, Finding, Job, ReviewCondition
from app.db.seed import seed, user_id
from app.llm.gateway import Gateway
from app.llm.types import AdapterRequest, AdapterResponse, ToolCall
from app.rag.store import get_rag_store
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
from tests.llm.fakes import fake_config

from synthetic.barbados import APPLICANTS  # isort: skip

PASSAGE = "cp-v09.s9.3"
DRAFT = {
    "summary": "The file has points to review. Two matters need attention. We should approve it.",
    "strengths": ["The credit score is within policy."],
    "points_to_review": [
        "Unsecured borrowing is above the limit.",
        "The income is 999,999.00 a month.",
    ],
    "questions": ["Which debts will be paid off?"],
    "conditions": [
        {
            "text": "Provide statements for the debts to be paid off.",
            "priority": "attention",
            "finding_ids": ["F1"],
        }
    ],
}


class PlModel:
    """Answers every call of the copilot; records every request."""

    name = "fake"

    def __init__(self) -> None:
        self.requests: list[AdapterRequest] = []

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        self.requests.append(request)
        if request.output_model is None:
            return self._tool_turn(request)
        name = request.output_model.__name__
        body: dict[str, Any]
        if name == "SupervisorDecision":
            first = "Round: 1" in request.messages[0].content
            body = {
                "tasks": [
                    {
                        "findings": ["F1"],
                        "agent": "guideline_researcher",
                        "ask": "What limits unsecured borrowing?",
                    },
                    {
                        "findings": ["F1"],
                        "agent": "whatif_analyst",
                        "ask": "Try a smaller amount.",
                    },
                ]
                if first
                else []
            }
        elif name == "GuidelineResearchNote":
            body = {
                "references": [
                    {
                        "passage_id": PASSAGE,
                        "summary": "The section limits unsecured borrowing against income.",
                        "quote": None,
                    },
                    {"passage_id": "cp-v09.s19", "summary": "Never opened.", "quote": None},
                ],
                # A figure the researcher worked out itself must not reach the Writer.
                "facts_to_check": ["The amount over the limit is 777,777.00."],
                "gaps": ["Nothing covers the 888,888.00 above it."],
            }
        elif name == "WhatIfNote":
            body = {
                "scenarios": [
                    {
                        "label": "a smaller amount",
                        "figure_refs": ["what_if.1.instalment", "what_if.1.debt_service_ratio"],
                        "explanation": "The instalment and the ratio would both be lower.",
                    }
                ]
            }
        elif name == "PlDraft":
            body = DRAFT
        elif name == "CriticVerdict":
            body = {"verdict": "pass", "fixes": []}
        else:
            raise AssertionError(name)
        return AdapterResponse(text=json.dumps(body), input_tokens=10, output_tokens=10)

    def _tool_turn(self, request: AdapterRequest) -> AdapterResponse:
        names = {t.name for t in request.tools}
        call = None
        if not any(m.tool_results for m in request.messages):
            if "search_passages" in names:
                call = ToolCall("1", "get_passage", {"passage_id": PASSAGE})
            elif "loan_what_if" in names:
                call = ToolCall("1", "loan_what_if", {"amount": 5000, "term_months": 48})
        return AdapterResponse(
            text="" if call else "I am ready.",
            tool_calls=(call,) if call else (),
            input_tokens=5,
            output_tokens=5,
        )


async def _submitted(
    client: httpx.AsyncClient,
    session: AsyncSession,
    factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    queue: FakeQueue,
) -> str:
    """Shanelle's application: it has exceptions to review."""
    await seed(session, PASSWORD)
    case_id, me = await _apply(client, APPLICANTS[1], "shanelle@example.test")
    await _read_documents(queue, storage, factory)
    await _ok(await client.post(f"{BORROWER}/applications/{case_id}/submit", headers=me))
    await _ok(await client.get(f"{LENDING}/cases/{case_id}", headers=_staff("admin")))
    return case_id


async def test_the_agents_research_try_terms_and_write_a_checked_memo(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    case_id = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue)
    model = PlModel()

    report = await run_pl_underwriting(
        session,
        uuid.UUID(case_id),
        user_id=user_id("admin"),
        gateway=Gateway({"fake": model}, fake_config()),
    )
    await session.commit()

    assert report.kind == ReportKind.CREDIT_MEMO
    narrative = report.sections["narrative"]
    assert narrative["summary"] == "The file has points to review."
    assert narrative["points_to_review"] == ["Unsecured borrowing is above the limit."]
    assert report.guardrail_results["removed"]
    asked = [
        r.messages[0].content
        for r in model.requests
        if r.output_model is not None and r.output_model.__name__ == "PlDraft"
    ]
    assert asked and not any("777,777" in text or "888,888" in text for text in asked)
    # Only the passage a tool opened may be cited.
    assert [r["passage_id"] for r in report.sections["policy_references"]] == [PASSAGE]
    (scenario,) = report.sections["what_if_scenarios"]
    # The analyst cited two figures; code adds which checks are still not within on those terms.
    assert [f["ref"] for f in scenario["figures"]] == [
        "what_if.1.instalment",
        "what_if.1.debt_service_ratio",
        "what_if.1.checks_not_within",
    ]
    assert all(f["working"] for f in scenario["figures"])

    findings = (
        await session.scalars(sa.select(Finding).where(Finding.report_id == report.id))
    ).all()
    assert findings and all(f.evidence for f in findings)
    (condition,) = (
        await session.scalars(
            sa.select(ReviewCondition).where(ReviewCondition.report_id == report.id)
        )
    ).all()
    assert condition.decision.value == "pending"
    ran = set(
        (
            await session.scalars(sa.select(AgentRun.agent).where(AgentRun.run_id == report.run_id))
        ).all()
    )
    assert {a.value for a in ran} >= {
        "supervisor",
        "guideline_researcher",
        "whatif_analyst",
        "researcher",
        "writer",
        "critic",
    }


async def test_running_the_copilot_is_a_job_and_conditions_are_the_reviewers(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    case_id = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue)
    admin = _staff("admin")
    url = f"{LENDING}/cases/{case_id}"

    fake_queue.calls.clear()
    file = await _ok(await docs_client.post(f"{url}/memo", headers=admin))
    assert file["agents_job"]["status"] == "queued"
    ((function, args, _),) = fake_queue.calls
    assert (function, args[2]) == ("run_agents", "personal_loan")
    await run_agents_job(
        session_factory,
        uuid.UUID(args[0]),
        user_id("admin"),
        "personal_loan",
        None,
        gateway=Gateway({"fake": PlModel()}, fake_config()),
    )
    job = await session.get(Job, uuid.UUID(args[0]), populate_existing=True)
    assert job is not None and job.status == JobStatus.SUCCEEDED, job
    file = await _ok(await docs_client.get(url, headers=admin))
    report = file["report"]
    assert report["current"] is True
    assert {a["agent"] for a in report["agents"]} >= {"supervisor", "writer", "critic"}
    (condition,) = report["conditions"]

    # Nothing is signed off while a suggestion is still waiting.
    early = await docs_client.post(f"{url}/memo/sign-off", headers=admin, json={})
    assert early.json()["code"] == "conditions_pending"
    item = f"{url}/memo/conditions/{condition['id']}"
    bare = await docs_client.post(item, headers=admin, json={"decision": "rejected"})
    assert bare.status_code == 422
    worded = await docs_client.post(
        item,
        headers=admin,
        json={"decision": "edited", "text": "Approve on receipt.", "reason": "Shorter."},
    )
    assert worded.json()["code"] == "decision_wording"
    file = await _ok(
        await docs_client.post(
            item,
            headers=admin,
            json={"decision": "edited", "text": "Provide card statements.", "reason": "Clearer."},
        )
    )
    (changed,) = file["report"]["conditions"]
    assert changed["text"] == condition["text"]  # the agents' words are kept
    assert changed["edited_text"] == "Provide card statements."
    file = await _ok(
        await docs_client.post(
            f"{url}/memo/conditions", headers=admin, json={"text": "Confirm the account to credit."}
        )
    )
    assert [c["source"] for c in file["report"]["conditions"]] == ["agent", "user"]

    await _ok(await docs_client.post(f"{url}/memo/sign-off", headers=admin, json={}))
    late = await docs_client.post(item, headers=admin, json={"decision": "accepted"})
    assert late.json()["code"] == "memo_signed"

    # An accepted condition holds Proceed back until someone marks it met.
    file = await _ok(await docs_client.get(url, headers=admin))
    assert "Mark each accepted condition as met." in file["outcome_blockers"]["proceed"]
    for item_row in file["report"]["conditions"]:
        file = await _ok(
            await docs_client.post(
                f"{url}/memo/conditions/{item_row['id']}/met",
                headers=admin,
                json={"text": "Statements received."},
            )
        )
    assert all(c["met"] for c in file["report"]["conditions"])
    assert "Mark each accepted condition as met." not in file["outcome_blockers"]["proceed"]

    # Running the copilot again keeps the accepted conditions, and what was marked met.
    fake_queue.calls.clear()
    await _ok(await docs_client.post(f"{url}/memo", headers=admin))
    ((_, args, _),) = fake_queue.calls
    await run_agents_job(
        session_factory,
        uuid.UUID(args[0]),
        user_id("admin"),
        "personal_loan",
        None,
        gateway=Gateway({"fake": PlModel()}, fake_config()),
    )
    again = await _ok(await docs_client.get(url, headers=admin))
    kept = [c for c in again["report"]["conditions"] if c["decision"] != "pending"]
    assert [c["edited_text"] or c["text"] for c in kept] == [
        "Provide card statements.",
        "Confirm the account to credit.",
    ]
    assert all(c["met"] for c in kept)


def test_a_sentence_in_which_the_model_counted_is_dropped() -> None:
    text = "Three routine checks remain. The limit is six times net income. Provide two payslips."
    assert without_counts(text) == "The limit is six times net income. Provide two payslips."


def test_the_credit_policy_is_not_in_the_mortgage_guideline_library() -> None:
    assert policy_store().passage(PASSAGE) is not None
    assert get_rag_store().passage(PASSAGE) is None
