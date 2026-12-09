"""The agentic loss mitigation research and report (spec 002, user story 2) against a real database.

The fake model answers every kind of call: the Supervisor's plan over the items code listed, a tool
turn (it asks for a tool, then says it is ready) and each schema-checked answer. What it cites is
read out of the prompt it is given, so it cites what a tool really returned, and it can be told to
find nothing for an item, to fail one agent, or to draft wording the checks must remove.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.dossier import LM_FEATURES, build_dossier
from app.agents.final_wording import suggests_change
from app.agents.guardrails import blocked_words, iter_texts
from app.agents.lm import NOT_FOUND, NOT_REACHED_REASON, run_lm_agents
from app.agents.tools import ToolContext, execute, tools_for
from app.db.enums import AgentName, AgentRunName, AgentRunStatus
from app.db.models import AnalysisRun, HardshipProfile, Line, Report
from app.llm.types import AdapterRequest, AdapterResponse, ToolCall
from app.rag.store import get_rag_store
from app.services import reports as report_views
from app.services.lm_pipeline_config import get_pipeline_config
from tests.db.lm_pipeline_helpers import (
    ANGELA,
    Fakes,
    angela_case,
    reports,
    runs,
    to_the_end,
    waterfall,
)
from tests.db.test_agents import RoutingModel, gateway

REACHED = ["repayment_plan", "forbearance", "payment_deferral", "loan_modification"]
NOT_REACHED = ["short_sale", "deed_in_lieu"]
SCENARIO_TEXT = "Hypothetical: with another documented income the target payment differs."
GOOD: dict[str, Any] = {
    "lender_view": "Foreclosure is a loss of 16,310.00 under illustrative settings.",
    "borrower_situation": "Hours were cut and the duration is unknown.",
    "option_reasons": [
        {"option": "forbearance", "reason": "The duration is not confirmed as temporary."},
        {"option": "loan_modification", "reason": "All conditions are met."},
    ],
    "missing_information": ["The August 2026 bank statement."],
    "compliance_points": ["Check the date the application was received."],
    "items_for_human_review": ["Confirm the hardship duration."],
}


def draft(**changes: Any) -> dict[str, Any]:
    return {**GOOD, **changes}


def _block(tag: str, text: str) -> str:
    found = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.S)
    return found[1] if found else ""


class LmModel(RoutingModel):
    """Answers every call of the agentic loss mitigation run; records every request."""

    def __init__(
        self,
        *,
        drafts: list[dict[str, Any]] | None = None,
        fail: set[str] | None = None,
        nothing_for: set[str] | None = None,
        scenario_text: str = SCENARIO_TEXT,
    ) -> None:
        super().__init__(drafts or [GOOD])
        self.fail = fail or set()
        self.nothing_for = nothing_for or set()  # items whose researcher cites no passage
        self.scenario_text = scenario_text

    def broke(self, kind: str) -> None:
        if kind in self.fail:
            raise RuntimeError(f"{kind} is down")

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        self.requests.append(request)
        if request.output_model is None:
            return self.tool_turn(request)
        return self.answer(request)

    def tool_turn(self, request: AdapterRequest) -> AdapterResponse:
        names = {t.name for t in request.tools}
        if any(m.tool_results for m in request.messages):
            return AdapterResponse(text="I am ready.", input_tokens=7, output_tokens=2)
        user = request.messages[0].content
        if "rules_what_if" in names:
            calls = [("rules_what_if", {"gross_monthly_income": "5000.00"})]
        elif "check_option_claims" in names:
            calls = [
                ("check_option_claims", {"text": "All conditions are met."}),
                ("get_hardship_profile", {}),
            ]
        else:
            regulation = "get_case_facts" in names
            self.broke("regulation" if regulation else "guideline")
            source = "regulation_x" if regulation else "guidelines"
            query = _block("question", user)
            calls = [("search_passages", {"query": query, "source_set": source})]
            if regulation:
                calls.append(("get_case_facts", {}))
        return AdapterResponse(
            text="",
            tool_calls=tuple(ToolCall(f"c{uuid.uuid4().hex[:6]}", n, a) for n, a in calls),
            input_tokens=7,
            output_tokens=2,
        )

    def answer(self, request: AdapterRequest) -> AdapterResponse:
        assert request.output_model is not None
        name = request.output_model.__name__
        user = request.messages[0].content
        body: dict[str, Any]
        if name == "LmSupervisorDecision":
            body = {"tasks": self.plan(user)}
        elif name == "GuidelineResearchNote":
            body = self.note(user)
        elif name == "WhatIfNote":
            results = _block("tool_results", user)
            refs = re.findall(r"(what_if\.\d+\.target_payment)\b", results)
            body = {
                "scenarios": [
                    {
                        "label": "another documented income",
                        "figure_refs": refs[:1],
                        "explanation": self.scenario_text,
                    }
                ]
            }
        elif name == "GuidelineAnswerResult":  # the classic Researcher's question
            body = {
                "status": "answered",
                "sentences": [
                    {"text": "The passage covers this point.", "citations": [1], "quote": None}
                ],
                "comparison": None,
                "facts_to_check": [],
            }
        elif name == "LmDraftV2":
            body = (
                self.writer_drafts.pop(0) if len(self.writer_drafts) > 1 else self.writer_drafts[0]
            )
        elif name == "CriticVerdict":
            body = {"verdict": "pass", "fixes": []}
        else:
            raise AssertionError(name)
        return AdapterResponse(text=json.dumps(body), input_tokens=11, output_tokens=5)

    def plan(self, user: str) -> list[dict[str, Any]]:
        items = re.findall(r"^- ((?:option|topic):\w+) \|", _block("items", user), re.M)
        round_two = "Round: 2" in user
        tasks = [
            {
                "items": [i],
                "agent": "guideline_researcher"
                if i.startswith("option:")
                else "regulation_researcher",
                "ask": ("Asked another way: " if round_two else "") + _ASK[i],
                "change": None,
            }
            for i in items
        ]
        if not round_two:
            tasks.append(
                {
                    "items": ["option:loan_modification"],
                    "agent": "whatif_analyst",
                    "ask": "Try a documented income of 5000.00",
                    "change": "budget",
                }
            )
        return tasks

    def note(self, user: str) -> dict[str, Any]:
        items = set(re.findall(r"(?:option|topic):\w+", _block("items", user)))
        found = re.findall(r"\[([\w\-]+\.[\w.\-]+)\]", _block("tool_results", user))
        ids = [] if items & self.nothing_for else found[:1]
        return {
            "references": [
                {"passage_id": i, "summary": "The passage covers this point.", "quote": None}
                for i in ids
            ],
            "facts_to_check": [],
            "gaps": [] if ids else ["Nothing in the passages searched covers this"],
        }

    def asked(self, name: str) -> list[AdapterRequest]:
        return [r for r in self.requests if r.output_model and r.output_model.__name__ == name]


_ASK = {
    "option:repayment_plan": "What are the conditions of a repayment plan?",
    "option:forbearance": "When is forbearance considered?",
    "option:payment_deferral": "What are the conditions of a payment deferral?",
    "option:loan_modification": "What are the conditions of a loan modification?",
    "topic:missing_document": "The application is missing a document. What must the servicer do?",
    "topic:evaluation_time": "How long does a servicer have to evaluate a complete application?",
}


async def finished(
    session: AsyncSession,
    factory: async_sessionmaker[AsyncSession],
    model: LmModel,
) -> tuple[Report, Any]:
    await angela_case(session)
    job = await to_the_end(session, factory, Fakes(model=model))
    assert job.error is None, job.error
    session.expire_all()
    report = (await reports(session))[-1]
    return report, await report_views.load_report_view(session, report)


def options_of(report: Report) -> dict[str, dict[str, Any]]:
    return {o["option"]: o for o in report.sections["options"]}


def rows(view: Any, agent: AgentRunName | AgentName) -> list[Any]:
    return [a for a in view.agent_runs if a.agent.value == agent.value]


def removed(report: Report) -> list[tuple[str, str]]:
    return [(r["where"], r["reason"]) for r in report.guardrail_results["removed"]]


# --- scenario 1: what the research covers -------------------------------------------------------


async def test_every_reached_option_has_its_guide_passage_and_regulation_x_is_listed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report, view = await finished(session, session_factory, LmModel())

    options = options_of(report)
    assert list(options) == REACHED + NOT_REACHED  # the investor's order, never ranked
    for name in REACHED:
        assert any(p.startswith("sample-investor-a-v1.") for p in options[name]["passage_ids"])
    for name in NOT_REACHED:
        assert options[name]["reason"] == NOT_REACHED_REASON
        assert options[name]["passage_ids"] == []
    cited = [r["passage_id"] for r in report.sections["guideline_references"]]
    assert any(p.startswith("reg-x-") for p in cited)
    scenarios = report.sections["scenarios"]
    assert scenarios and all("hypothetical" in s["explanation"].lower() for s in scenarios)
    names = {a.agent.value for a in view.agent_runs}
    assert names >= {
        "supervisor",
        "guideline_researcher",
        "regulation_researcher",
        "whatif_analyst",
        "researcher",
        "writer",
        "critic",
    }
    assert view.agent_tool_calls


async def test_each_agent_run_records_the_skills_it_was_given(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report, view = await finished(session, session_factory, LmModel())

    guide = {s for a in rows(view, AgentRunName.GUIDELINE_RESEARCHER) for s in a.skills}
    assert "lm-investor-forbearance@1" in guide
    regulation = rows(view, AgentRunName.REGULATION_RESEARCHER)
    assert all(a.skills == ["regx-incomplete-application@1"] for a in regulation)
    assert rows(view, AgentRunName.WHATIF_ANALYST)[0].skills == ["whatif-budget-change@1"]
    run = await session.get(AnalysisRun, report.run_id)
    assert run is not None and run.config_versions["skills"]["version"]


async def test_a_what_if_stores_nothing_and_changes_no_status(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = LmModel()
    await finished(session, session_factory, model)

    assert len(await runs(session, "lm_recommendation")) == 1
    assert {o.option.value: o.status.value for o in await waterfall(session)} == {
        "repayment_plan": "not_met",
        "forbearance": "not_met",
        "payment_deferral": "not_met",
        "loan_modification": "met",
        "short_sale": "not_reached",
        "deed_in_lieu": "not_reached",
    }


# --- scenario 2: one follow-up round ------------------------------------------------------------


async def test_a_gap_gets_one_follow_up_round_and_is_then_said_so(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = LmModel(nothing_for={"option:forbearance"})

    report, view = await finished(session, session_factory, model)

    assert len(rows(view, AgentRunName.SUPERVISOR)) == 2
    assert len(model.asked("LmSupervisorDecision")) == 2
    not_found = NOT_FOUND + _ASK["option:forbearance"]
    assert any(f.startswith(NOT_FOUND) for f in report.sections["facts_to_check"]), not_found
    writer = model.asked("LmDraftV2")[0].messages[0].content
    assert NOT_FOUND in writer


# --- scenario 3: what the checks remove ---------------------------------------------------------


async def test_a_claim_about_an_unmet_option_is_returned_once_then_removed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    claiming = draft(
        option_reasons=[
            {"option": "forbearance", "reason": "The forbearance conditions are met."},
            {"option": "loan_modification", "reason": "All conditions are met."},
        ]
    )
    model = LmModel(drafts=[claiming])

    report, _ = await finished(session, session_factory, model)

    assert len(model.asked("LmDraftV2")) == 2  # returned once, and only once
    assert report.guardrail_results["critic_returned_draft"] is True
    assert ("option_reasons[0]", "unsupported option claim") in removed(report)
    options = options_of(report)
    assert options["forbearance"]["reason"] == "not available"
    assert options["forbearance"]["status"] == "not_met"  # written by code
    assert options["loan_modification"]["reason"] == "All conditions are met."


async def test_a_what_if_figure_without_the_word_hypothetical_is_removed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    unlabelled = draft(
        lender_view="Foreclosure is a loss of 16,310.00. The target payment would be 1,750.00."
    )
    model = LmModel(drafts=[unlabelled])

    report, _ = await finished(session, session_factory, model)

    assert ("lender_view", "unlabelled hypothetical figure") in removed(report)
    assert report.sections["lender_view"] == "Foreclosure is a loss of 16,310.00."


async def test_an_unknown_ref_or_an_unread_citation_is_removed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    unread = draft(
        items_for_human_review=[
            "Check hardship.made_up before use.",
            "See sample-investor-a-v1.made-up.9 first.",
            "Confirm the hardship duration.",
        ]
    )
    model = LmModel(drafts=[unread])

    report, _ = await finished(session, session_factory, model)

    assert report.sections["items_for_human_review"] == ["Confirm the hardship duration."]
    wheres = {where for where, _ in removed(report)}
    assert {"items_for_human_review[0]", "items_for_human_review[1]"} <= wheres


async def test_no_field_of_a_saved_report_holds_decision_wording_or_a_suggested_override(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    class Leaking(LmModel):
        def plan(self, user: str) -> list[dict[str, Any]]:
            tasks = super().plan(user)
            tasks[0]["ask"] = "Is the borrower eligible for a repayment plan?"
            return tasks

        def note(self, user: str) -> dict[str, Any]:
            facts = [
                "Whether the duration should be overridden to resolved",
                "the date received",
                "The date received.",
                "Whether the hardship override is in the file",
            ]
            return {**super().note(user), "facts_to_check": facts}

    suggesting = draft(
        items_for_human_review=[
            "Whether the hardship can be confirmed as temporary given the file.",
            "Confirm the hardship duration.",
        ]
    )

    report, _ = await finished(session, session_factory, Leaking(drafts=[suggesting]))

    assert report.sections["items_for_human_review"] == ["Confirm the hardship duration."]
    # Nothing is overridden on this case, repeats go and each line starts with a capital.
    assert report.sections["facts_to_check"] == ["The date received"]
    held = [report.sections, report.guardrail_results]
    extra = get_agents_config().extra_blocked_words
    patterns = get_pipeline_config().config.change_suggestions
    assert [
        (path, text)
        for path, text in iter_texts(held)
        if blocked_words(text, extra) or suggests_change(text, patterns)
    ] == []


# --- scenario 4: one agent fails, and is run again ----------------------------------------------


async def test_a_failed_researcher_leaves_only_its_part_and_the_researcher_can_be_rerun(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report, view = await finished(session, session_factory, LmModel(fail={"regulation"}))

    failed = [a for a in view.agent_runs if a.status == AgentRunStatus.FAILED]
    assert failed and {a.agent.value for a in failed} == {"regulation_researcher"}
    assert any("regulation_researcher" in k for k in report.guardrail_results["agents_failed"])
    assert report.sections["lender_view"] == GOOD["lender_view"]
    assert options_of(report)["loan_modification"]["reason"] == "All conditions are met."
    run = await session.get(AnalysisRun, report.run_id)
    assert run is not None

    model = LmModel()
    again = await run_lm_agents(session, run, rerun=AgentName.RESEARCHER, gateway=gateway(model))
    await session.commit()

    assert again.version == report.version + 1
    assert model.asked("LmSupervisorDecision") and model.asked("GuidelineResearchNote")
    assert "regulation_researcher" not in str(again.guardrail_results["agents_failed"])
    cited = [r["passage_id"] for r in again.sections["guideline_references"]]
    assert any(p.startswith("reg-x-") for p in cited)


# --- no words of the hardship letter reach any agent --------------------------------------------


async def letter_lines(session: AsyncSession, document_id: uuid.UUID) -> list[str]:
    found = await session.scalars(sa.select(Line.text).where(Line.document_id == document_id))
    return [" ".join(t.split()) for t in found if len(t.split()) >= 5]


def everything_sent(request: AdapterRequest) -> str:
    parts = [request.system or ""]
    for message in request.messages:
        parts.append(message.content or "")
        parts += [r.content for r in message.tool_results or ()]
    return " ".join(" ".join(parts).split())


async def test_no_wording_of_the_hardship_letter_reaches_any_agent(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = LmModel()
    letter = await angela_case(session)
    assert letter is not None
    job = await to_the_end(session, session_factory, Fakes(model=model))
    assert job.error is None, job.error
    lines = await letter_lines(session, letter)

    assert lines and model.requests
    for request in model.requests:
        sent = everything_sent(request)
        assert not [ln for ln in lines if ln in sent]


async def test_looking_up_evidence_returns_no_letter_line_when_a_reason_is_sensitive(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    letter = await angela_case(session)
    assert letter is not None
    job = await to_the_end(session, session_factory, Fakes(model=LmModel()))
    assert job.error is None, job.error
    profile = await session.scalar(
        sa.select(HardshipProfile)
        .where(HardshipProfile.case_id == ANGELA)
        .order_by(HardshipProfile.created_at.desc())
        .limit(1)
    )
    assert profile is not None
    profile.primary_reason = {**profile.primary_reason, "category": "medical_or_disability"}
    await session.flush()
    lines = await letter_lines(session, letter)
    config = get_agents_config()
    dossier = await build_dossier(session, ANGELA, LM_FEATURES, skip_codes=config.skip_codes)
    ctx = ToolContext(
        session=session, case_id=ANGELA, config=config, store=get_rag_store(), dossier=dossier
    )
    tools = tools_for("lookup_evidence")

    assert dossier.refs()
    for ref in sorted(dossier.refs()):
        done = await execute(tools, ctx, ToolCall("l1", "lookup_evidence", {"ref": ref}))
        text = " ".join(done.result.content.split())
        assert not [ln for ln in lines if ln in text], ref


# --- the classic path ---------------------------------------------------------------------------


async def test_with_agentic_research_off_the_classic_researcher_runs(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.agents.case_graph as case_graph
    import app.agents.jobs as jobs
    import app.agents.lm as lm

    shipped = get_agents_config()

    def classic() -> AgentsConfig:
        return shipped.model_copy(
            update={"graph": shipped.graph.model_copy(update={"agentic_lm": False})}
        )

    monkeypatch.setattr(jobs, "get_agents_config", classic)
    monkeypatch.setattr(lm, "get_agents_config", classic)
    monkeypatch.setattr(case_graph, "get_agents_config", classic)
    model = LmModel()

    report, view = await finished(session, session_factory, model)

    assert not model.asked("LmSupervisorDecision")
    assert not [r for r in model.requests if r.output_model is None]  # no tool turns
    assert model.asked("GuidelineAnswerResult")
    assert not rows(view, AgentRunName.SUPERVISOR)
    assert list(options_of(report)) == REACHED + NOT_REACHED
    assert report.sections["scenarios"] == []
