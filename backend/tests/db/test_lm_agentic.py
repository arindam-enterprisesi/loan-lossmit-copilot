"""The agentic loss mitigation research and report (spec 002, user story 2) against a real database.

The fake model (``tests/agents/lm_fakes.py``) answers every agent: the Supervisor calls the three
sub-agent tools over the items code listed and then ``coverage``, each sub-agent asks for a tool and
then answers, and what it cites is read out of what the tools returned. It can be told to find
nothing for an item, to fail one agent, or to draft wording the checks must remove.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.common.dossier import LM_FEATURES, build_dossier
from app.agents.common.guardrails import blocked_words, iter_texts
from app.agents.config import AgentsConfig, get_agents_config
from app.agents.loss_mitigation.final_wording import suggests_change
from app.agents.loss_mitigation.run import NOT_FOUND, NOT_REACHED_REASON, run_lm_agents
from app.agents.tools import ToolContext
from app.db.demo.loan_record import seed_loan_record
from app.db.enums import AgentName, AgentRunName, AgentRunStatus, ReportKind
from app.db.models import AnalysisRun, HardshipProfile, Line, Report
from app.db.seed import seed
from app.rag.store import get_rag_store
from app.services import reports as report_views
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.recommendation_runs import run_recommendation_rules
from tests.agents.lm_fakes import ASK, LmFake
from tests.agents.test_lm_tools import run_tool
from tests.db.lm_pipeline_helpers import (
    ANGELA,
    LM_DRAFT,
    Fakes,
    angela_case,
    reports,
    runs,
    to_the_end,
    waterfall,
)
from tests.db.test_hardship_budget_api import DATA
from tests.samples.hardship import seed_hardship_profile

REACHED = ["repayment_plan", "forbearance", "payment_deferral", "loan_modification"]
NOT_REACHED = ["short_sale", "deed_in_lieu"]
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


def lm_fake(*, drafts: list[dict[str, Any]] | None = None, **kwargs: Any) -> LmFake:
    return LmFake(drafts=drafts or [GOOD], **kwargs)


async def finished(
    session: AsyncSession,
    factory: async_sessionmaker[AsyncSession],
    model: LmFake,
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
    report, view = await finished(session, session_factory, lm_fake())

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
    report, view = await finished(session, session_factory, lm_fake())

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
    model = lm_fake()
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


# --- the Supervisor's tools --------------------------------------------------------------------


def graph_settings(monkeypatch: pytest.MonkeyPatch, **graph: Any) -> None:
    """The shipped agent settings with some graph settings changed, for the whole pipeline."""
    import app.agents.jobs as jobs
    import app.agents.loss_mitigation.pipeline as pipeline
    import app.agents.loss_mitigation.run as run

    shipped = get_agents_config()

    def changed() -> AgentsConfig:
        return shipped.model_copy(update={"graph": shipped.graph.model_copy(update=graph)})

    for module in (jobs, run, pipeline):
        monkeypatch.setattr(module, "get_agents_config", changed)


def plan_of(report: Report) -> dict[str, Any]:
    plan: dict[str, Any] = report.guardrail_results["research"]["plan"]
    return plan


def supervisor_calls(view: Any) -> list[Any]:
    return [c for c in view.agent_tool_calls if c.agent == AgentRunName.SUPERVISOR]


async def test_the_supervisor_asks_every_sub_agent_in_one_turn_and_then_checks_coverage(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = lm_fake()

    report, view = await finished(session, session_factory, model)

    plan = plan_of(report)
    assert plan["source"] == "supervisor"
    assert len(plan["tasks"]) == 7  # four options, two topics, one what-if
    assert len(model.asked("supervisor")) == 3  # the calls, coverage, then done
    calls = supervisor_calls(view)
    assert sorted(c.tool for c in calls) == sorted(
        ["ask_guide_researcher"] * 4
        + ["ask_regulation_researcher"] * 2
        + ["ask_whatif_analyst", "coverage"]
    )
    assert all(c.error is None for c in calls)
    assert all(a.status == AgentRunStatus.SUCCEEDED for a in rows(view, AgentRunName.SUPERVISOR))
    assert len(rows(view, AgentRunName.GUIDELINE_RESEARCHER)) == 4


async def test_a_tool_refuses_an_item_code_did_not_list_and_the_run_goes_on(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    class Wandering(LmFake):
        def plan(self, items: list[str], gaps: list[str]) -> list[tuple[str, dict[str, Any]]]:
            made_up = ("ask_guide_researcher", {"items": ["option:made_up"], "ask": "What now?"})
            topic = ("ask_guide_researcher", {"items": ["topic:evaluation_time"], "ask": "Why?"})
            return [made_up, topic, *super().plan(items, gaps)]

    report, view = await finished(session, session_factory, Wandering(drafts=[GOOD]))

    assert len(plan_of(report)["tasks"]) == 7  # neither refused task was run
    refused = [c.error for c in supervisor_calls(view) if c.error]
    assert len(refused) >= 1 and all("cannot be used" in e or "too many" in e for e in refused)
    assert report.sections["lender_view"] == GOOD["lender_view"]


async def test_the_task_limit_holds(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_settings(monkeypatch, max_lm_research_tasks=3)

    report, view = await finished(session, session_factory, lm_fake())

    assert len(plan_of(report)["tasks"]) == 3
    assert len(rows(view, AgentRunName.GUIDELINE_RESEARCHER)) <= 3


async def test_with_no_usable_sub_agent_result_the_fixed_tasks_run(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = lm_fake(supervise=False)  # the Supervisor calls no tool

    report, view = await finished(session, session_factory, model)

    plan = plan_of(report)
    assert plan["source"] == "default"
    assert len(plan["tasks"]) == 6  # one per item; the default tasks have no what-if
    assert len(rows(view, AgentRunName.SUPERVISOR)) == 1
    assert report.sections["scenarios"] == []
    assert any(
        p.startswith("reg-x-")
        for p in (r["passage_id"] for r in report.sections["guideline_references"])
    )


# --- scenario 2: one follow-up round ------------------------------------------------------------


async def test_a_gap_gets_one_follow_up_and_is_then_said_so(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = lm_fake(nothing_for={"option:forbearance"})

    report, view = await finished(session, session_factory, model)

    assert len(rows(view, AgentRunName.SUPERVISOR)) == 1  # one agent run, with its tool calls
    asked = [r for r in model.asked("guideline_researcher") if ASK["option:forbearance"] in r.sent]
    follow_up = [r for r in asked if "Asked another way" in r.sent]
    assert len(asked) == 4 and len(follow_up) == 2  # two model calls each: the search, the answer
    assert any(f.startswith(NOT_FOUND) for f in report.sections["facts_to_check"])
    assert NOT_FOUND in model.asked("lm_writer")[0].sent


# --- scenario 3: what the checks remove ---------------------------------------------------------


async def test_a_claim_about_an_unmet_option_is_returned_once_then_removed(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    scored: list[tuple[str, dict[str, float]]],
) -> None:
    claiming = draft(
        option_reasons=[
            {"option": "forbearance", "reason": "The forbearance conditions are met."},
            {"option": "loan_modification", "reason": "All conditions are met."},
        ]
    )
    model = lm_fake(drafts=[claiming])

    report, _ = await finished(session, session_factory, model)

    assert len(model.asked("lm_writer")) == 2  # returned once, and only once
    assert report.guardrail_results["critic_returned_draft"] is True
    assert ("option_reasons[0]", "unsupported option claim") in removed(report)
    ((_, scores),) = [s for s in scored if s[0] == "work.lm_recommendation"]
    assert scores["checks_removed"] >= 1 and scores["agent_failed"] == 0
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
    model = lm_fake(drafts=[unlabelled])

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
    model = lm_fake(drafts=[unread])

    report, _ = await finished(session, session_factory, model)

    assert report.sections["items_for_human_review"] == ["Confirm the hardship duration."]
    wheres = {where for where, _ in removed(report)}
    assert {"items_for_human_review[0]", "items_for_human_review[1]"} <= wheres


async def test_no_field_of_a_saved_report_holds_decision_wording_or_a_suggested_override(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    class Leaking(LmFake):
        def plan(self, items: list[str], gaps: list[str]) -> list[tuple[str, dict[str, Any]]]:
            calls = super().plan(items, gaps)
            calls[0][1]["ask"] = "Is the borrower eligible for a repayment plan?"
            return calls

        def note(self, user: str, tool_text: str) -> dict[str, Any]:
            facts = [
                "Whether the duration should be overridden to resolved",
                "the date received",
                "The date received.",
                "Whether the hardship override is in the file",
            ]
            return {**super().note(user, tool_text), "facts_to_check": facts}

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
    report, view = await finished(session, session_factory, lm_fake(fail={"regulation"}))

    failed = [a for a in view.agent_runs if a.status == AgentRunStatus.FAILED]
    assert failed and {a.agent.value for a in failed} == {"regulation_researcher"}
    assert any("regulation_researcher" in k for k in report.guardrail_results["agents_failed"])
    assert report.sections["lender_view"] == GOOD["lender_view"]
    assert options_of(report)["loan_modification"]["reason"] == "All conditions are met."
    run = await session.get(AnalysisRun, report.run_id)
    assert run is not None

    model = lm_fake()
    with Fakes(model=model).active():
        again = await run_lm_agents(session, run, rerun=AgentName.RESEARCHER)
    await session.commit()

    assert again.version == report.version + 1
    assert model.asked("supervisor") and model.asked("guideline_researcher")
    assert "regulation_researcher" not in str(again.guardrail_results["agents_failed"])
    cited = [r["passage_id"] for r in again.sections["guideline_references"]]
    assert any(p.startswith("reg-x-") for p in cited)


# --- no words of the hardship letter reach any agent --------------------------------------------


async def letter_lines(session: AsyncSession, document_id: uuid.UUID) -> list[str]:
    found = await session.scalars(sa.select(Line.text).where(Line.document_id == document_id))
    return [" ".join(t.split()) for t in found if len(t.split()) >= 5]


async def test_no_wording_of_the_hardship_letter_reaches_any_agent(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    model = lm_fake()
    letter = await angela_case(session)
    assert letter is not None
    job = await to_the_end(session, session_factory, Fakes(model=model))
    assert job.error is None, job.error
    lines = await letter_lines(session, letter)

    assert lines and model.requests
    assert {r.task for r in model.requests} >= {"supervisor", "guideline_researcher", "critic"}
    for request in model.requests:
        assert not [ln for ln in lines if ln in request.sent]


async def test_looking_up_evidence_returns_no_letter_line_when_a_reason_is_sensitive(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    letter = await angela_case(session)
    assert letter is not None
    job = await to_the_end(session, session_factory, Fakes(model=lm_fake()))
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

    assert dossier.refs()
    for ref in sorted(dossier.refs()):
        done = await run_tool(ctx, "lookup_evidence", ref=ref)
        text = " ".join(done.text.split())
        assert not [ln for ln in lines if ln in text], ref


# --- the classic path ---------------------------------------------------------------------------


async def test_with_agentic_research_off_the_classic_researcher_runs(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.agents.jobs as jobs
    import app.agents.loss_mitigation.pipeline as pipeline
    import app.agents.loss_mitigation.run as run

    shipped = get_agents_config()

    def classic() -> AgentsConfig:
        return shipped.model_copy(
            update={"graph": shipped.graph.model_copy(update={"agentic_lm": False})}
        )

    monkeypatch.setattr(jobs, "get_agents_config", classic)
    monkeypatch.setattr(run, "get_agents_config", classic)
    monkeypatch.setattr(pipeline, "get_agents_config", classic)
    model = lm_fake()

    report, view = await finished(session, session_factory, model)

    assert not model.asked("supervisor")
    assert not model.asked("guideline_researcher") and not model.asked("regulation_researcher")
    assert [r for r in model.asked("gateway") if r.output_model == "GuidelineAnswerResult"]
    assert not rows(view, AgentRunName.SUPERVISOR)
    assert list(options_of(report)) == REACHED + NOT_REACHED
    assert report.sections["scenarios"] == []


async def test_the_classic_researcher_cites_the_rules_passages_and_regulation_x(
    session: AsyncSession,
) -> None:
    """The fixed questions put to the guideline assistant, on a waterfall run of the rules."""
    await seed(session, "demo-pass")
    await seed_hardship_profile(session, ANGELA)
    await seed_loan_record(session, ANGELA, DATA["loan_record"])
    run = await run_recommendation_rules(session, ANGELA)
    config = get_agents_config()
    classic = config.model_copy(
        update={"graph": config.graph.model_copy(update={"agentic_lm": False})}
    )
    fakes = Fakes(model=lm_fake(drafts=[LM_DRAFT], supervise=False, search=False))

    with fakes.active():
        report = await run_lm_agents(session, run, config=classic)

    assert report.kind == ReportKind.LM_RECOMMENDATION and report.run_id == run.id
    refs = [r["passage_id"] for r in report.sections["guideline_references"]]
    assert any(r.startswith("sample-investor-a-v1.") for r in refs)  # the rules' passages
    assert any(r.startswith("reg-x-1024-41.") for r in refs)  # the Researcher's
    assert report.sections["facts_to_check"] == ["The date the application was received"]
    asked = fakes.model.asked("gateway")
    assert any(
        "Case " in r.sent for r in asked
    )  # the case facts went with the Regulation X questions
    assert not fakes.model.asked("supervisor")
