"""The personal loan underwriting copilot: a Supervisor calls sub-agent tools that search the
credit policy and try other loan terms, a Writer drafts, a Critic and code check. A scripted chat
model per task stands in (``app.llm.models.model_override``); no gateway, no network.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.jobs import run_agents_job
from app.agents.personal_banking.case import policy_store
from app.agents.personal_banking.run import run_pl_underwriting, without_counts
from app.db.enums import JobStatus, ReportKind
from app.db.models import AgentRun, AgentToolCall, Finding, Job, ReviewCondition
from app.db.seed import seed, user_id
from app.llm.models import model_override
from app.rag.store import get_rag_store
from app.storage import Storage
from tests.agents.fakes import ScriptedChatModel, call, reply, script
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
NOTE = {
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
SCENARIOS = {
    "scenarios": [
        {
            "label": "a smaller amount",
            "figure_refs": ["what_if.1.instalment", "what_if.1.debt_service_ratio"],
            "explanation": "The instalment and the ratio would both be lower.",
        }
    ]
}


class PlModels:
    """One scripted model per task, as a ``model_override`` factory. The sub-agents of a turn run
    side by side, so each task has a model of its own; the Writer and the Critic answer every
    time they are asked."""

    def __init__(self) -> None:
        self.models: dict[str, ScriptedChatModel] = {
            "supervisor": script(
                reply(
                    calls=[
                        call(
                            "ask_policy_researcher",
                            {"findings": ["F1"], "ask": "What limits unsecured borrowing?"},
                        ),
                        call(
                            "ask_whatif_analyst",
                            {"findings": ["F1"], "ask": "Try a smaller amount."},
                        ),
                        call(
                            "ask_policy_researcher",
                            {"findings": ["F99"], "ask": "A finding that does not exist."},
                        ),
                    ]
                ),
                reply(calls=[call("coverage")]),
                "The research is done.",
            ),
            # The checks task the code adds in round one may need one more look-up.
            "guideline_researcher": script(*self._researcher() * 3),
            "whatif_analyst": script(
                reply(calls=[call("loan_what_if", {"amount": 5000, "term_months": 48})]),
                reply(text=json.dumps(SCENARIOS)),
            ),
            "underwriting_writer": script(*[reply(text=json.dumps(DRAFT))] * 3),
            "critic": script(*[reply(text='{"verdict": "pass", "fixes": []}')] * 3),
        }

    @staticmethod
    def _researcher() -> list[Any]:
        return [
            reply(calls=[call("get_passage", {"passage_id": PASSAGE})]),
            reply(text=json.dumps(NOTE)),
        ]

    def __call__(self, task: str, provider: str | None = None) -> ScriptedChatModel:
        return self.models[task]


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
    models = PlModels()

    with model_override(models):
        report = await run_pl_underwriting(session, uuid.UUID(case_id), user_id=user_id("admin"))
    await session.commit()

    assert report.kind == ReportKind.CREDIT_MEMO
    narrative = report.sections["narrative"]
    assert narrative["summary"] == "The file has points to review."
    # Code's own account of the consolidation comes first; nothing is marked paid off yet.
    debts, *written = narrative["points_to_review"]
    assert debts.startswith("No existing debt is counted as paid off by this loan.")
    assert "Total debt goes up by BBD 15,000.00." in debts
    assert written == ["Unsecured borrowing is above the limit."]
    assert report.guardrail_results["removed"]
    asked = [
        "\n".join(m.text for m in seen) for seen in models.models["underwriting_writer"].calls_seen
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
    conditions = (
        await session.scalars(
            sa.select(ReviewCondition)
            .where(ReviewCondition.report_id == report.id)
            .order_by(ReviewCondition.position)
        )
    ).all()
    # Code's two for a consolidation, then the Writer's own.
    assert len(conditions) == 3
    assert conditions[-1].text == DRAFT["conditions"][0]["text"]
    assert all(c.decision.value == "pending" for c in conditions)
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
    # The Supervisor's tool calls are on the audit trail: the asks never are, only their IDs.
    trail = (
        await session.scalars(
            sa.select(AgentToolCall)
            .where(AgentToolCall.run_id == report.run_id, AgentToolCall.agent == "supervisor")
            .order_by(AgentToolCall.seq)
        )
    ).all()
    assert sorted(t.tool for t in trail) == [
        "ask_policy_researcher",
        "ask_policy_researcher",
        "ask_whatif_analyst",
        "coverage",
    ]  # the three calls of one turn finish in any order
    asked = [t for t in trail if t.tool == "ask_policy_researcher"]
    assert all("ask" not in t.arguments and "ask_length" in t.arguments for t in asked)
    (refused,) = [t for t in asked if t.error]
    assert "no such finding" in refused.error and refused.arguments["findings"] == ["F99"]
    # The what-if analyst's own call is recorded under it, and the figures it computed may be cited.
    (what_if,) = (
        await session.scalars(
            sa.select(AgentToolCall).where(
                AgentToolCall.run_id == report.run_id, AgentToolCall.tool == "loan_what_if"
            )
        )
    ).all()
    assert what_if.arguments == {"amount": 5000, "term_months": 48}
    plan = report.guardrail_results["research"]["plan"]
    assert plan["source"] == "supervisor"
    assert [t["agent"] for t in plan["tasks"][:2]] == ["guideline_researcher", "whatif_analyst"]


async def test_running_the_copilot_is_a_job_and_conditions_are_the_reviewers(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
    scored: list[tuple[str, dict[str, float]]],
) -> None:
    case_id = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue)
    admin = _staff("admin")
    url = f"{LENDING}/cases/{case_id}"

    fake_queue.calls.clear()
    file = await _ok(await docs_client.post(f"{url}/memo", headers=admin))
    assert file["agents_job"]["status"] == "queued"
    ((function, args, _),) = fake_queue.calls
    assert (function, args[2]) == ("run_agents", "personal_loan")
    with model_override(PlModels()):
        await run_agents_job(
            session_factory, uuid.UUID(args[0]), user_id("admin"), "personal_loan", None
        )
    job = await session.get(Job, uuid.UUID(args[0]), populate_existing=True)
    assert job is not None and job.status == JobStatus.SUCCEEDED, job
    assert [name for name, _ in scored] == ["work.pl_memo"]
    file = await _ok(await docs_client.get(url, headers=admin))
    report = file["report"]
    assert report["current"] is True
    assert {a["agent"] for a in report["agents"]} >= {"supervisor", "writer", "critic"}
    # Code writes the consolidation conditions, then comes the Writer's own.
    *coded, condition = report["conditions"]
    assert [c["text"] for c in coded] == [
        "Confirm that the debts this loan pays off are paid directly to the creditors.",
        "Explain the increase in total debt of BBD 15,000.00 and how it is affordable.",
    ]
    for c in coded:
        await _ok(
            await docs_client.post(
                f"{url}/memo/conditions/{c['id']}",
                headers=admin,
                json={"decision": "rejected", "reason": "Not needed here."},
            )
        )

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
    changed = file["report"]["conditions"][-1]
    assert changed["text"] == condition["text"]  # the agents' words are kept
    assert changed["edited_text"] == "Provide card statements."
    file = await _ok(
        await docs_client.post(
            f"{url}/memo/conditions", headers=admin, json={"text": "Confirm the account to credit."}
        )
    )
    assert [c["source"] for c in file["report"]["conditions"]][-2:] == ["agent", "user"]

    await _ok(await docs_client.post(f"{url}/memo/sign-off", headers=admin, json={}))
    late = await docs_client.post(item, headers=admin, json={"decision": "accepted"})
    assert late.json()["code"] == "memo_signed"

    # An accepted condition holds Proceed back until someone marks it met.
    file = await _ok(await docs_client.get(url, headers=admin))
    assert "Mark each accepted condition as met." in file["outcome_blockers"]["proceed"]
    for item_row in [c for c in file["report"]["conditions"] if c["decision"] != "rejected"]:
        file = await _ok(
            await docs_client.post(
                f"{url}/memo/conditions/{item_row['id']}/met",
                headers=admin,
                json={"text": "Statements received."},
            )
        )
    assert all(c["met"] for c in file["report"]["conditions"] if c["decision"] != "rejected")
    assert "Mark each accepted condition as met." not in file["outcome_blockers"]["proceed"]

    # Running the copilot again keeps the accepted conditions, and what was marked met.
    fake_queue.calls.clear()
    await _ok(await docs_client.post(f"{url}/memo", headers=admin))
    ((_, args, _),) = fake_queue.calls
    with model_override(PlModels()):
        await run_agents_job(
            session_factory, uuid.UUID(args[0]), user_id("admin"), "personal_loan", None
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


async def test_a_check_condition_needs_the_check_and_consolidation_names_the_balance(
    docs_client: httpx.AsyncClient,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    s3_storage: Storage,
    fake_queue: FakeQueue,
) -> None:
    case_id = await _submitted(docs_client, session, session_factory, s3_storage, fake_queue)
    admin = _staff("admin")
    url = f"{LENDING}/cases/{case_id}"
    file = await _ok(await docs_client.get(url, headers=admin))
    loan = next(d for d in file["debts"] if d["balance"] == "9500.00")
    marked = {"key": loan["key"], "paid_off": True, "note": "Settlement letter seen."}
    await _ok(await docs_client.post(f"{url}/debts", headers=admin, json=marked))

    async def run_memo(condition: str) -> dict[str, Any]:
        draft = {**DRAFT, "conditions": [{**DRAFT["conditions"][0], "text": condition}]}
        models = PlModels()
        models.models["underwriting_writer"] = script(*[reply(text=json.dumps(draft))] * 3)
        fake_queue.calls.clear()
        await _ok(await docs_client.post(f"{url}/memo", headers=admin))
        ((_, args, _),) = fake_queue.calls
        with model_override(models):
            await run_agents_job(
                session_factory, uuid.UUID(args[0]), user_id("admin"), "personal_loan", None
            )
        return await _ok(await docs_client.get(url, headers=admin))

    file = await run_memo("Record the sanctions and AML check.")
    first = file["report"]["sections"]["narrative"]["points_to_review"][0]
    assert "pays off BBD 9,500.00" in first
    assert "Total debt goes up by BBD 5,500.00." in first

    *coded, condition = file["report"]["conditions"]
    for c in [*coded, condition]:
        item = f"{url}/memo/conditions/{c['id']}"
        await _ok(await docs_client.post(item, headers=admin, json={"decision": "accepted"}))
    early = await docs_client.post(f"{item}/met", headers=admin, json={"text": "Screened."})
    assert early.json()["code"] == "check_not_recorded"

    # Asked for again in other words, it is not listed twice.
    file = await run_memo("Record the sanctions and AML check, including identity.")
    # Nothing is listed twice: the same conditions as before, all still accepted.
    assert [c["decision"] for c in file["report"]["conditions"]] == ["accepted"] * 3
    condition = file["report"]["conditions"][-1]
    assert condition["text"] == "Record the sanctions and AML check."
    assert condition["met"] is None

    check = {"kind": "sanctions_aml", "result": "clear", "note": "Lists searched."}
    file = await _ok(await docs_client.post(f"{url}/checks", headers=admin, json=check))
    item = f"{url}/memo/conditions/{condition['id']}/met"
    file = await _ok(await docs_client.post(item, headers=admin, json={"text": "Screened."}))
    assert file["report"]["conditions"][-1]["met"]
