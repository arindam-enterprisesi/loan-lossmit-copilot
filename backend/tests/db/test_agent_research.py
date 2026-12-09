"""The agentic underwriting copilot (plan step 5): a Supervisor plans the research, sub-agents with
tools do it, the Critic has tools, and code checks everything before it reaches the report.

The fake model answers every kind of call: the Supervisor's plan, a tool turn (it asks for a tool,
then says it is ready), and each schema-checked answer. It reads the passage IDs and figures the
tools returned out of the prompt it is given, so what it cites is what a tool really gave it, and
it can be told to cite things it was not given, to fail, or to answer slowly.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.underwriting import run_underwriting
from app.db.enums import AgentName, AgentRunName
from app.db.seed import seed
from app.llm.gateway import Gateway
from app.llm.types import AdapterRequest, AdapterResponse, ToolCall
from app.rag import meaning
from app.rag.store import build_store
from app.rag.vectors import MemoryVectorRepository
from app.services import asset_runs, reports
from tests.agents.test_tools import stored_what_if
from tests.db.test_agents import BAD_DRAFT, DANIEL, GOOD_DRAFT, stored_assets
from tests.llm.fakes import fake_config
from tests.rag.fakes import FakeEmbeddings, meaning_gateway

F1_ASK = "How are deposit accounts and gift funds verified for the funds to close?"
F2_ASK = "What happens if a statement page is missing?"
WHAT_IF_ASK = "What if the funds to close were lower?"
NOTHING_ASK = "zzqx wvut plorp"
PLAN = [
    {"findings": ["F1"], "agent": "guideline_researcher", "ask": F1_ASK},
    {"findings": ["F1"], "agent": "whatif_analyst", "ask": WHAT_IF_ASK},
    {"findings": ["F2"], "agent": "guideline_researcher", "ask": F2_ASK},
]


class AgenticModel:
    """Answers every call of the agentic copilot; records every request."""

    name = "fake"

    def __init__(
        self,
        *,
        plans: dict[int, list[dict[str, Any]]] | None = None,
        drafts: list[dict[str, Any]] | None = None,
        critic: str = "pass",
        fail: set[str] | None = None,
        delay: float = 0.0,
        cite: list[str] | None = None,
        scenario_text: str = "The DTI would be 44.11%.",
    ) -> None:
        self.plans = {1: PLAN} if plans is None else plans
        self.drafts = drafts or [GOOD_DRAFT]
        self.critic = critic
        self.fail = fail or set()
        self.delay = delay
        self.cite = cite  # passage IDs to cite instead of the one a tool returned
        self.scenario_text = scenario_text
        self.requests: list[AdapterRequest] = []
        self.in_flight = 0
        self.most_in_flight = 0

    # --- bookkeeping -----------------------------------------------------------------------

    def structured(self, name: str) -> int:
        return sum(1 for r in self.requests if r.output_model and r.output_model.__name__ == name)

    def tool_turns(self, tool: str) -> int:
        return sum(1 for r in self.requests if r.output_model is None and tool in _names(r))

    def broke(self, kind: str) -> None:
        if kind in self.fail:
            raise RuntimeError(f"{kind} is down")

    # --- the model ---------------------------------------------------------------------------

    async def complete(self, request: AdapterRequest) -> AdapterResponse:
        self.requests.append(request)
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if request.output_model is None:
                return self.tool_turn(request)
            return self.answer(request)
        finally:
            self.in_flight -= 1

    def tool_turn(self, request: AdapterRequest) -> AdapterResponse:
        names = _names(request)
        asked_before = any(m.tool_results for m in request.messages)
        if asked_before:
            return AdapterResponse(text="I am ready.", input_tokens=7, output_tokens=2)
        user = request.messages[0].content
        if "search_passages" in names:
            self.broke("guideline")
            question = re.search(r"<question>\n(.*?)\n</question>", user, re.S)
            assert question is not None
            call = ToolCall(f"c{uuid.uuid4().hex[:6]}", "search_passages", {"query": question[1]})
            return AdapterResponse(text="", tool_calls=(call,), input_tokens=7, output_tokens=2)
        if "what_if" in names:
            self.broke("whatif")
            call = ToolCall(f"c{uuid.uuid4().hex[:6]}", "what_if", {"loan_amount": "320000.00"})
            return AdapterResponse(text="", tool_calls=(call,), input_tokens=7, output_tokens=2)
        self.broke("critic_tools")
        calls = (
            ToolCall("k1", "lookup_evidence", {"ref": "assets.dti"}),
            ToolCall("k2", "check_wording", {"text": "Documented assets are short."}),
        )
        return AdapterResponse(text="", tool_calls=calls, input_tokens=7, output_tokens=2)

    def answer(self, request: AdapterRequest) -> AdapterResponse:
        assert request.output_model is not None
        name = request.output_model.__name__
        user = request.messages[0].content
        if name == "SupervisorDecision":
            self.broke("supervisor")
            round_no = int(re.search(r"Round: (\d+)", user)[1])  # type: ignore[index]
            body: dict[str, Any] = {"tasks": self.plans.get(round_no, [])}
        elif name == "GuidelineResearchNote":
            body = self.guideline_note(user)
        elif name == "WhatIfNote":
            refs = re.findall(r"(what_if\.\d+\.dti)", user)
            body = {
                "scenarios": [
                    {
                        "label": "with lower funds to close",
                        "figure_refs": refs[:1],
                        "explanation": self.scenario_text,
                    }
                ]
            }
        elif name == "CriticVerdict":
            body = {"verdict": self.critic, "fixes": []}
        elif name == "UnderwritingDraft":
            body = self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0]
        else:
            raise AssertionError(name)
        return AdapterResponse(text=json.dumps(body), input_tokens=11, output_tokens=5)

    def guideline_note(self, user: str) -> dict[str, Any]:
        block = re.search(r"<tool_results>\n(.*?)\n</tool_results>", user, re.S)
        found = re.findall(r"\[([\w\-]+\.[\w.\-]+)\]", block[1] if block else "")
        ids = self.cite if self.cite is not None else found[:1]
        refs = [
            {"passage_id": i, "summary": "The passage covers this point.", "quote": None}
            for i in ids
        ]
        return {
            "references": refs,
            "facts_to_check": ["The date the statement was received"] if refs else [],
            "gaps": [] if refs else ["Nothing in the guidelines searched covers this"],
        }


def _names(request: AdapterRequest) -> set[str]:
    return {t.name for t in request.tools}


def gateway(model: AgenticModel) -> Gateway:
    return Gateway({"fake": model}, fake_config())


def agentic_config(**graph: Any) -> AgentsConfig:
    config = get_agents_config()
    return config.model_copy(
        update={"graph": config.graph.model_copy(update={"agentic_underwriting": True, **graph})}
    )


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


@pytest.fixture(autouse=True)
def the_what_if_service(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(session: Any, case_id: Any, changes: Any, **kwargs: Any) -> Any:
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Set the graph settings for a test (the shipped ones, underwriting agentic)."""
    import app.agents.underwriting as underwriting

    def set_graph(**graph: Any) -> AgentsConfig:
        chosen = agentic_config(**graph)
        monkeypatch.setattr(underwriting, "get_agents_config", lambda: chosen)
        return chosen

    set_graph()
    return set_graph


async def run(session: AsyncSession, model: AgenticModel, **kwargs: Any) -> Any:
    await stored_assets(session)
    report = await run_underwriting(session, DANIEL, gateway=gateway(model), **kwargs)
    return report, await reports.load_report_view(session, report)


def names(view: Any) -> list[str]:
    return [a.agent.value for a in view.agent_runs]


# --- the whole run -----------------------------------------------------------------------------


async def test_the_supervisor_plans_the_sub_agents_research_and_the_critic_uses_tools(
    session: AsyncSession,
) -> None:
    model = AgenticModel()

    report, view = await run(session, model)

    count = {n: names(view).count(n) for n in set(names(view))}
    assert count == {
        "supervisor": 1,
        "guideline_researcher": 2,
        "whatif_analyst": 1,
        "researcher": 1,
        "writer": 1,
        "critic": 1,
    }
    assert all(a.status.value == "succeeded" for a in view.agent_runs)
    # Each sub-agent's tool calls are in the audit trail, with the finding they were for.
    trail = {(t.agent, t.tool, t.scope) for t in view.agent_tool_calls}
    assert (AgentRunName.GUIDELINE_RESEARCHER, "search_passages", "F1") in trail
    assert (AgentRunName.GUIDELINE_RESEARCHER, "search_passages", "F2") in trail
    assert (AgentRunName.WHATIF_ANALYST, "what_if", "F1") in trail
    assert (AgentRunName.CRITIC, "lookup_evidence", None) in trail
    assert (AgentRunName.CRITIC, "check_wording", None) in trail
    assert all(t.error is None for t in view.agent_tool_calls)
    assert report.guardrail_results["agents_failed"] == {}


async def test_the_report_has_checked_references_and_a_what_if_scenario_with_its_working(
    session: AsyncSession,
) -> None:
    report, _ = await run(session, AgenticModel())

    refs = report.sections["guideline_references"]
    assert refs and all(r["passage_id"].count(".") >= 1 for r in refs)
    [scenario] = report.sections["what_if_scenarios"]
    assert scenario["findings"] == ["F1"] and scenario["label"] == "with lower funds to close"
    assert scenario["figures"] == [
        {
            "ref": "what_if.1.dti",
            "value": "44.11%",
            "working": "(1,980.00 + 658.00) / 5,980.00 = 44.11%",
        }
    ]
    research = report.guardrail_results["research"]
    assert research["plan"]["source"] == "supervisor" and research["plan"]["rounds"] == 1
    assert research["removed"] == [] and research["failed"] == []


async def test_the_run_log_records_who_answered_and_what_each_agent_used(
    session: AsyncSession,
) -> None:
    _, view = await run(session, AgenticModel())

    guideline = next(a for a in view.agent_runs if a.agent == AgentRunName.GUIDELINE_RESEARCHER)
    assert guideline.prompt_id == "guideline-researcher@1" and guideline.provider == "fake"
    assert (guideline.input_tokens, guideline.output_tokens) == (7 + 7 + 11, 2 + 2 + 5)
    assert guideline.output is not None and guideline.output["tool_calls"] == 1
    critic = next(a for a in view.agent_runs if a.agent == AgentRunName.CRITIC)
    assert critic.prompt_id == "critic@2" and critic.output["tool_calls"] == 2  # type: ignore[index]


# --- when the Supervisor cannot plan -----------------------------------------------------------


async def test_a_supervisor_that_fails_falls_back_to_the_fixed_questions(
    session: AsyncSession,
) -> None:
    model = AgenticModel(fail={"supervisor"})

    report, view = await run(session, model)

    supervisor = next(a for a in view.agent_runs if a.agent == AgentRunName.SUPERVISOR)
    assert supervisor.status.value == "failed"
    assert report.guardrail_results["agents_failed"] == {"supervisor": "RuntimeError"}
    research = report.guardrail_results["research"]
    assert research["plan"]["source"] == "default"
    asked = [t["ask"] for t in research["plan"]["tasks"]]
    assert "How are deposit accounts and gift funds verified for the funds to close?" in asked
    assert report.sections["guideline_references"]  # the report still has its research


async def test_a_plan_with_nothing_usable_in_it_also_falls_back(session: AsyncSession) -> None:
    bad = [{"findings": ["F99"], "agent": "guideline_researcher", "ask": "Invented finding"}]

    report, _ = await run(session, AgenticModel(plans={1: bad}))

    assert report.guardrail_results["research"]["plan"]["source"] == "default"


async def test_an_empty_plan_also_falls_back(session: AsyncSession) -> None:
    report, _ = await run(session, AgenticModel(plans={1: []}))

    assert report.guardrail_results["research"]["plan"]["source"] == "default"


async def test_a_plan_over_the_task_limit_is_cut_to_the_limit(
    session: AsyncSession, config: Any
) -> None:
    config(max_research_tasks=1)

    report, view = await run(session, AgenticModel())

    assert len(report.guardrail_results["research"]["plan"]["tasks"]) == 1
    assert names(view).count("guideline_researcher") + names(view).count("whatif_analyst") == 1


# --- when a sub-agent fails --------------------------------------------------------------------


async def test_a_failed_what_if_leaves_the_guideline_research_and_the_report_complete(
    session: AsyncSession,
) -> None:
    report, view = await run(session, AgenticModel(fail={"whatif"}))

    assert report.guardrail_results["agents_failed"] == {"whatif_analyst:F1": "RuntimeError"}
    assert report.guardrail_results["research"]["failed"] == ["whatif_analyst:F1"]
    assert report.sections["guideline_references"] and report.sections["what_if_scenarios"] == []
    failed = [a for a in view.agent_runs if a.status.value == "failed"]
    assert [a.agent for a in failed] == [AgentRunName.WHATIF_ANALYST]


async def test_when_every_sub_agent_fails_the_research_is_not_available(
    session: AsyncSession,
) -> None:
    report, _ = await run(session, AgenticModel(fail={"guideline", "whatif"}))

    assert report.sections["guideline_references"] == "not available"
    assert report.guardrail_results["agents_failed"]["researcher"] == "ResearchFailed"
    assert "guideline_researcher:F1" in report.guardrail_results["agents_failed"]
    assert report.sections["potential_risks"]  # the Writer still wrote from the dossier


# --- code checks what the sub-agents write ------------------------------------------------------


async def test_a_passage_no_tool_returned_never_reaches_the_report(session: AsyncSession) -> None:
    model = AgenticModel(cite=["made.up.passage"])

    report, _ = await run(session, model)

    assert report.sections["guideline_references"] == []
    removed = report.guardrail_results["research"]["removed"]
    assert removed and all(r["reason"] == "cites a passage no tool returned" for r in removed)


async def test_a_what_if_figure_the_tool_did_not_return_never_reaches_the_report(
    session: AsyncSession,
) -> None:
    model = AgenticModel(scenario_text="The DTI would be about 43%.")

    report, _ = await run(session, model)

    assert report.sections["what_if_scenarios"] == []
    assert report.guardrail_results["research"]["removed"] == [
        {"where": "scenarios[0]", "reason": "a figure is not the tool's: 43"}
    ]


async def test_the_critic_cannot_pass_a_draft_the_code_checks_found_wrong(
    session: AsyncSession,
) -> None:
    model = AgenticModel(drafts=[BAD_DRAFT, GOOD_DRAFT], critic="pass")

    report, view = await run(session, model)

    critic = next(a for a in view.agent_runs if a.agent == AgentRunName.CRITIC)
    assert critic.output is not None and critic.output["verdict"] == "fix"  # overruled by code
    assert critic.output["code_checks"]
    assert model.structured("UnderwritingDraft") == 2  # the Writer went round once
    assert report.guardrail_results["critic_returned_draft"] is True


# --- the second round --------------------------------------------------------------------------


async def test_a_finding_with_no_supporting_passage_gets_one_follow_up_round(
    session: AsyncSession,
) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    second = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": F2_ASK}]
    model = AgenticModel(plans={1: first, 2: second})

    report, view = await run(session, model)

    assert names(view).count("supervisor") == 2  # the plan, then the follow-up
    research = report.guardrail_results["research"]
    assert research["plan"]["rounds"] == 2 and len(research["plan"]["tasks"]) == 2
    assert report.sections["guideline_references"]  # the follow-up found a passage
    assert research["gaps"] == [
        {"findings": ["F2"], "text": "Nothing in the guidelines searched covers this"}
    ]


async def test_there_is_never_a_third_round(session: AsyncSession) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    second = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": "qqzz vvbb nnmm"}]
    model = AgenticModel(plans={1: first, 2: second, 3: second})

    report, view = await run(session, model)

    assert names(view).count("supervisor") == 2
    assert report.guardrail_results["research"]["plan"]["rounds"] == 2
    assert report.sections["guideline_references"] == []


async def test_the_supervisor_is_not_asked_again_when_there_is_no_gap(
    session: AsyncSession,
) -> None:
    _, view = await run(session, AgenticModel())

    assert names(view).count("supervisor") == 1


async def test_a_follow_up_that_repeats_an_earlier_ask_is_not_run(session: AsyncSession) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    model = AgenticModel(plans={1: first, 2: first})  # "try again" with exactly the same words

    report, _ = await run(session, model)

    assert len(report.guardrail_results["research"]["plan"]["tasks"]) == 1


# --- re-running one agent ----------------------------------------------------------------------


async def test_rerunning_the_writer_or_the_critic_reuses_the_research(
    session: AsyncSession,
) -> None:
    model = AgenticModel(drafts=[GOOD_DRAFT])
    first, _ = await run(session, model)
    run_row = await session.get(reports.AnalysisRun, first.run_id)
    sub_agent_calls = lambda: model.structured("SupervisorDecision") + model.tool_turns("what_if")  # noqa: E731
    before = sub_agent_calls()

    second = await run_underwriting(
        session, DANIEL, run=run_row, rerun=AgentName.CRITIC, gateway=gateway(model)
    )
    third = await run_underwriting(
        session, DANIEL, run=run_row, rerun=AgentName.WRITER, gateway=gateway(model)
    )

    assert (second.version, third.version) == (2, 3)
    assert sub_agent_calls() == before  # no Supervisor, no sub-agent was asked again
    assert second.sections["guideline_references"] == first.sections["guideline_references"]
    assert third.sections["what_if_scenarios"] == first.sections["what_if_scenarios"]


async def test_rerunning_the_researcher_plans_and_researches_again(session: AsyncSession) -> None:
    model = AgenticModel()
    first, _ = await run(session, model)
    run_row = await session.get(reports.AnalysisRun, first.run_id)
    plans_before = model.structured("SupervisorDecision")

    second = await run_underwriting(
        session, DANIEL, run=run_row, rerun=AgentName.RESEARCHER, gateway=gateway(model)
    )

    assert model.structured("SupervisorDecision") == plans_before + 1
    assert second.version == 2 and second.sections["guideline_references"]
    # Nothing the first pass left in the state leaks into the second.
    assert second.guardrail_results["research"]["plan"]["rounds"] == 1


# --- progress and concurrency ------------------------------------------------------------------


async def test_the_stages_follow_the_graph_and_never_go_back(session: AsyncSession) -> None:
    seen: list[tuple[str, float]] = []

    async def progress(stage: str, value: float) -> None:
        seen.append((stage, value))

    await run(session, AgenticModel(), progress=progress)

    stages = list(dict.fromkeys(s for s, _ in seen))
    assert stages == [
        "planning",
        "researching",
        "reviewing",
        "merging",
        "writing",
        "checking",
        "guardrails",
        "report",
    ]
    values = [v for _, v in seen]
    assert values == sorted(values) and values[-1] < 1


async def test_the_follow_up_round_does_not_move_the_progress_back(session: AsyncSession) -> None:
    seen: list[float] = []

    async def progress(stage: str, value: float) -> None:
        seen.append(value)

    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    second = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": F2_ASK}]
    await run(session, AgenticModel(plans={1: first, 2: second}), progress=progress)

    assert seen == sorted(seen)


async def test_sub_agents_run_side_by_side_up_to_the_configured_limit(
    session: AsyncSession, config: Any
) -> None:
    config(research_concurrency=3)
    wide = AgenticModel(delay=0.03)

    await run(session, wide)

    assert 2 <= wide.most_in_flight <= 3


async def test_a_limit_of_one_runs_them_one_at_a_time(session: AsyncSession, config: Any) -> None:
    config(research_concurrency=1)
    narrow = AgenticModel(delay=0.01)

    report, _ = await run(session, narrow)

    assert narrow.most_in_flight == 1
    assert report.guardrail_results["agents_failed"] == {}  # and the run is just as complete


# --- the fixed questions stay available --------------------------------------------------------


async def test_with_agentic_research_off_the_copilot_asks_the_fixed_questions(
    session: AsyncSession, config: Any
) -> None:
    from tests.db.test_agents import RoutingModel

    config(agentic_underwriting=False)
    await stored_assets(session)
    classic = RoutingModel([GOOD_DRAFT])

    report = await run_underwriting(
        session, DANIEL, gateway=Gateway({"fake": classic}, fake_config())
    )

    assert classic.count("GuidelineAnswerResult") >= 1  # the guideline assistant, as before
    assert "research" not in report.guardrail_results
    assert "what_if_scenarios" not in report.sections


async def test_the_fixed_questions_record_how_every_passage_was_found(
    session: AsyncSession,
) -> None:
    from tests.db.test_agents import RoutingModel, classic_config

    await stored_assets(session)
    store = build_store()
    everything = FakeEmbeddings({"": 0.9})  # every passage matches by meaning
    await meaning.prepare(store, meaning_gateway(everything), MemoryVectorRepository())

    report = await run_underwriting(
        session,
        DANIEL,
        config=classic_config(),
        store=store,
        gateway=Gateway({"fake": RoutingModel([GOOD_DRAFT])}, fake_config()),
    )
    view = await reports.load_report_view(session, report)

    [researcher] = [a for a in view.agent_runs if a.agent.value == "researcher"]
    assert researcher.output is not None
    searches = researcher.output["searches"]
    assert [s["key"] for s in searches] == [q["key"] for q in researcher.output["questions"]]
    for search in searches:
        assert (search["mode"], search["reason"]) == ("hybrid", None)
        assert search["model"] == "fake:fake-embed"
        assert search["settings_version"] == store.config.version
        assert search["passages"]
        for passage in search["passages"]:
            assert set(passage) == {"passage_id", "found_by", "score", "similarity", "fused"}
    retrieved = {p["passage_id"] for s in searches for p in s["passages"]}
    cited = {r["passage_id"] for r in researcher.output["references"]}
    assert cited and cited < retrieved  # only retrieved passages, and the uncited ones are kept
