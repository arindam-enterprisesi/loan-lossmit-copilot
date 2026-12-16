"""The agentic underwriting copilot: a Supervisor hands the research to sub-agents it calls as
tools, the Critic has tools, and code checks everything before it reaches the report.

The fake team (``tests/agents/uw_fakes.py``) answers every agent of the run by the task it was built
for. It reads the passage IDs and figures the tools returned out of the conversation, so what it
cites is what a tool really gave it, and it can be told to cite things it was not given, to fail, or
to answer slowly.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentsConfig, get_agents_config
from app.agents.underwriting.run import run_underwriting
from app.db.enums import AgentName, AgentRunName
from app.db.seed import seed
from app.llm.gateway import Gateway
from app.llm.models import model_override
from app.rag import meaning
from app.rag.store import build_store
from app.rag.vectors import MemoryVectorRepository
from app.services import asset_runs, reports
from tests.agents.test_tools import stored_what_if
from tests.agents.uw_fakes import (
    F2_ASK,
    NOTHING_ASK,
    PLAN,
    Team,
)
from tests.db.test_agents import BAD_DRAFT, DANIEL, GOOD_DRAFT, stored_assets
from tests.llm.fakes import fake_config
from tests.rag.fakes import FakeEmbeddings, meaning_gateway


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
    import app.agents.underwriting.run as underwriting

    def set_graph(**graph: Any) -> AgentsConfig:
        chosen = agentic_config(**graph)
        monkeypatch.setattr(underwriting, "get_agents_config", lambda: chosen)
        return chosen

    set_graph()
    return set_graph


def team(**kwargs: Any) -> Team:
    return Team(good_draft=GOOD_DRAFT, **kwargs)


async def run(session: AsyncSession, model: Team, **kwargs: Any) -> Any:
    await stored_assets(session)
    with model_override(model.factory):
        report = await run_underwriting(session, DANIEL, **kwargs)
    return report, await reports.load_report_view(session, report)


def names(view: Any) -> list[str]:
    return [a.agent.value for a in view.agent_runs]


# --- the whole run -----------------------------------------------------------------------------


async def test_the_supervisor_calls_the_sub_agents_and_the_critic_uses_tools(
    session: AsyncSession,
) -> None:
    report, view = await run(session, team())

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
    # The Supervisor's own calls (the sub-agents as tools, then the coverage check) are there too,
    # with the finding IDs and no more of what it asked.
    assert (AgentRunName.SUPERVISOR, "ask_guideline_researcher", None) in trail
    assert (AgentRunName.SUPERVISOR, "ask_whatif_analyst", None) in trail
    assert (AgentRunName.SUPERVISOR, "coverage", None) in trail
    asked = [t for t in view.agent_tool_calls if t.tool == "ask_guideline_researcher"]
    assert all(set(t.arguments) == {"findings"} for t in asked)
    errors = [(t.agent.value, t.tool, t.error) for t in view.agent_tool_calls if t.error]
    assert errors == []
    assert report.guardrail_results["agents_failed"] == {}


async def test_the_supervisor_hands_out_all_its_tasks_in_one_turn(session: AsyncSession) -> None:
    model = team()

    await run(session, model)

    [supervisor] = [m for m in model.models if m.task == "supervisor"]
    first_turn = next(m for m in supervisor.calls_seen[1] if isinstance(m, AIMessage))
    assert [c["name"] for c in first_turn.tool_calls] == [
        "ask_guideline_researcher",
        "ask_whatif_analyst",
        "ask_guideline_researcher",
    ]
    answers = [m for m in supervisor.calls_seen[1] if isinstance(m, ToolMessage)]
    assert len(answers) == 3 and all(a.status == "success" for a in answers)
    # What goes back is a short account: IDs and counts, not the sub-agent's whole answer.
    assert all(len(a.text) < 300 for a in answers)


async def test_the_report_has_checked_references_and_a_what_if_scenario_with_its_working(
    session: AsyncSession,
) -> None:
    report, _ = await run(session, team())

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
    _, view = await run(session, team())

    guideline = next(a for a in view.agent_runs if a.agent == AgentRunName.GUIDELINE_RESEARCHER)
    assert guideline.prompt_id == "guideline-researcher@2"
    assert (guideline.input_tokens, guideline.output_tokens) == (7 + 11, 2 + 5)
    assert guideline.output is not None and guideline.output["tool_calls"] == 1
    critic = next(a for a in view.agent_runs if a.agent == AgentRunName.CRITIC)
    assert critic.prompt_id == "critic@3" and critic.output["tool_calls"] == 2  # type: ignore[index]
    supervisor = next(a for a in view.agent_runs if a.agent == AgentRunName.SUPERVISOR)
    assert supervisor.prompt_id == "supervisor@2"
    assert supervisor.output is not None and supervisor.output["tasks"] == 3


# --- what a sub-agent tool refuses ---------------------------------------------------------------


async def test_a_finding_that_does_not_exist_is_refused_by_the_tool(session: AsyncSession) -> None:
    bad = [{"findings": ["F99"], "agent": "guideline_researcher", "ask": "Invented finding"}]
    good = PLAN[2:]

    report, view = await run(session, team(plans={1: [*bad, *good]}))

    refused = [t for t in view.agent_tool_calls if t.error]
    assert len(refused) == 1 and refused[0].tool == "ask_guideline_researcher"
    assert "F99" not in refused[0].error  # the reason is given, the argument is not echoed
    assert [t["findings"] for t in report.guardrail_results["research"]["plan"]["tasks"]] == [
        ["F2"]
    ]
    assert report.guardrail_results["research"]["plan"]["source"] == "supervisor"


async def test_a_plan_over_the_task_limit_is_cut_to_the_limit(
    session: AsyncSession, config: Any
) -> None:
    config(max_research_tasks=1)

    report, view = await run(session, team())

    assert len(report.guardrail_results["research"]["plan"]["tasks"]) == 1
    assert names(view).count("guideline_researcher") + names(view).count("whatif_analyst") == 1
    assert any(t.error for t in view.agent_tool_calls if t.agent == AgentRunName.SUPERVISOR)


async def test_a_task_that_repeats_an_earlier_one_is_not_run_again(session: AsyncSession) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    # "try again" with exactly the same words
    report, _ = await run(session, team(plans={1: first, 2: first}))

    assert len(report.guardrail_results["research"]["plan"]["tasks"]) == 1


# --- when the Supervisor cannot plan -----------------------------------------------------------


async def test_a_supervisor_that_fails_falls_back_to_the_fixed_questions(
    session: AsyncSession,
) -> None:
    report, view = await run(session, team(fail={"supervisor"}))

    supervisor = next(a for a in view.agent_runs if a.agent == AgentRunName.SUPERVISOR)
    assert supervisor.status.value == "failed"
    assert report.guardrail_results["agents_failed"] == {"supervisor": "AgentModelError"}
    research = report.guardrail_results["research"]
    assert research["plan"]["source"] == "default"
    asked = [t["ask"] for t in research["plan"]["tasks"]]
    assert "How are deposit accounts and gift funds verified for the funds to close?" in asked
    assert report.sections["guideline_references"]  # the report still has its research


async def test_a_plan_with_nothing_usable_in_it_also_falls_back(session: AsyncSession) -> None:
    bad = [{"findings": ["F99"], "agent": "guideline_researcher", "ask": "Invented finding"}]

    report, _ = await run(session, team(plans={1: bad}))

    assert report.guardrail_results["research"]["plan"]["source"] == "default"


async def test_an_empty_plan_also_falls_back(session: AsyncSession) -> None:
    report, _ = await run(session, team(plans={1: []}))

    assert report.guardrail_results["research"]["plan"]["source"] == "default"


# --- when a sub-agent fails --------------------------------------------------------------------


async def test_a_failed_what_if_leaves_the_guideline_research_and_the_report_complete(
    session: AsyncSession,
) -> None:
    report, view = await run(session, team(fail={"whatif"}))

    assert report.guardrail_results["agents_failed"] == {"whatif_analyst:F1": "AgentModelError"}
    assert report.guardrail_results["research"]["failed"] == ["whatif_analyst:F1"]
    assert report.sections["guideline_references"] and report.sections["what_if_scenarios"] == []
    failed = [a for a in view.agent_runs if a.status.value == "failed"]
    assert [a.agent for a in failed] == [AgentRunName.WHATIF_ANALYST]


async def test_when_every_sub_agent_fails_the_research_is_not_available(
    session: AsyncSession,
) -> None:
    report, _ = await run(session, team(fail={"guideline", "whatif"}))

    assert report.sections["guideline_references"] == "not available"
    assert report.guardrail_results["agents_failed"]["researcher"] == "ResearchFailed"
    assert "guideline_researcher:F1" in report.guardrail_results["agents_failed"]
    assert report.sections["potential_risks"]  # the Writer still wrote from the dossier


# --- code checks what the sub-agents write ------------------------------------------------------


async def test_a_passage_no_tool_returned_never_reaches_the_report(session: AsyncSession) -> None:
    report, _ = await run(session, team(cite=["made.up.passage"]))

    assert report.sections["guideline_references"] == []
    removed = report.guardrail_results["research"]["removed"]
    assert removed and all(r["reason"] == "cites a passage no tool returned" for r in removed)


async def test_a_what_if_figure_the_tool_did_not_return_never_reaches_the_report(
    session: AsyncSession,
) -> None:
    report, _ = await run(session, team(scenario_text="The DTI would be about 43%."))

    assert report.sections["what_if_scenarios"] == []
    assert report.guardrail_results["research"]["removed"] == [
        {"where": "scenarios[0]", "reason": "a figure is not the tool's: 43"}
    ]


async def test_the_critic_cannot_pass_a_draft_the_code_checks_found_wrong(
    session: AsyncSession,
) -> None:
    model = team(drafts=[BAD_DRAFT, GOOD_DRAFT], critic="pass")

    report, view = await run(session, model)

    critic = next(a for a in view.agent_runs if a.agent == AgentRunName.CRITIC)
    assert critic.output is not None and critic.output["verdict"] == "fix"  # overruled by code
    assert critic.output["code_checks"]
    assert model.count("underwriting_writer") == 2  # the Writer went round once
    assert report.guardrail_results["critic_returned_draft"] is True


# --- a follow-up --------------------------------------------------------------------------------


async def test_a_finding_with_no_supporting_passage_gets_a_follow_up_in_the_same_run(
    session: AsyncSession,
) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    second = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": F2_ASK}]

    report, view = await run(session, team(plans={1: first, 2: second}))

    assert (
        names(view).count("supervisor") == 1
    )  # one Supervisor run: it saw the gap and asked again
    research = report.guardrail_results["research"]
    assert research["plan"]["rounds"] == 2 and len(research["plan"]["tasks"]) == 2
    assert report.sections["guideline_references"]  # the follow-up found a passage
    assert research["gaps"] == [
        {"findings": ["F2"], "text": "Nothing in the guidelines searched covers this"}
    ]


async def test_there_is_never_a_third_round(session: AsyncSession) -> None:
    first = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": NOTHING_ASK}]
    second = [{"findings": ["F2"], "agent": "guideline_researcher", "ask": "qqzz vvbb nnmm"}]

    report, _ = await run(session, team(plans={1: first, 2: second, 3: second}))

    assert report.guardrail_results["research"]["plan"]["rounds"] == 2
    assert report.sections["guideline_references"] == []


async def test_without_a_gap_there_is_one_round(session: AsyncSession) -> None:
    report, _ = await run(session, team())

    assert report.guardrail_results["research"]["plan"]["rounds"] == 1


# --- re-running one agent ----------------------------------------------------------------------


async def test_rerunning_the_writer_or_the_critic_reuses_the_research(
    session: AsyncSession,
) -> None:
    model = team(drafts=[GOOD_DRAFT])
    first, _ = await run(session, model)
    run_row = await session.get(reports.AnalysisRun, first.run_id)
    research_calls = lambda: model.count("supervisor") + model.count("whatif_analyst")  # noqa: E731
    before = research_calls()

    with model_override(model.factory):
        second = await run_underwriting(session, DANIEL, run=run_row, rerun=AgentName.CRITIC)
        third = await run_underwriting(session, DANIEL, run=run_row, rerun=AgentName.WRITER)

    assert (second.version, third.version) == (2, 3)
    assert research_calls() == before  # no Supervisor, no sub-agent was asked again
    assert second.sections["guideline_references"] == first.sections["guideline_references"]
    assert third.sections["what_if_scenarios"] == first.sections["what_if_scenarios"]


async def test_rerunning_the_researcher_plans_and_researches_again(session: AsyncSession) -> None:
    model = team()
    first, _ = await run(session, model)
    run_row = await session.get(reports.AnalysisRun, first.run_id)
    supervisor_before = model.count("supervisor")

    with model_override(model.factory):
        second = await run_underwriting(session, DANIEL, run=run_row, rerun=AgentName.RESEARCHER)

    assert model.count("supervisor") > supervisor_before
    assert second.version == 2 and second.sections["guideline_references"]
    # Nothing the first pass left in the state leaks into the second.
    assert second.guardrail_results["research"]["plan"]["rounds"] == 1
    assert len(second.guardrail_results["research"]["plan"]["tasks"]) == 3


# --- progress and concurrency ------------------------------------------------------------------


async def test_the_stages_follow_the_graph_and_never_go_back(session: AsyncSession) -> None:
    seen: list[tuple[str, float]] = []

    async def progress(stage: str, value: float) -> None:
        seen.append((stage, value))

    await run(session, team(), progress=progress)

    stages = list(dict.fromkeys(s for s, _ in seen))
    assert stages == ["researching", "writing", "checking", "guardrails", "report"]
    values = [v for _, v in seen]
    assert values == sorted(values) and values[-1] < 1


async def test_sub_agents_run_side_by_side(session: AsyncSession) -> None:
    wide = team(delay=0.03)

    await run(session, wide)

    assert 2 <= wide.most_in_flight <= 3


async def test_the_fixed_tasks_run_up_to_the_configured_limit(
    session: AsyncSession, config: Any
) -> None:
    config(research_concurrency=1)
    narrow = team(delay=0.01, fail={"supervisor"})

    report, _ = await run(session, narrow)

    assert narrow.most_in_flight == 1
    assert report.guardrail_results["research"]["plan"]["source"] == "default"


# --- the fixed questions stay available --------------------------------------------------------


async def test_with_agentic_research_off_the_copilot_asks_the_fixed_questions(
    session: AsyncSession, config: Any
) -> None:
    from tests.db.test_agents import RoutingModel

    config(agentic_underwriting=False)
    await stored_assets(session)
    classic = RoutingModel([GOOD_DRAFT])
    writing = team(critic_tools=False)

    with model_override(writing.factory):
        report = await run_underwriting(
            session, DANIEL, gateway=Gateway({"fake": classic}, fake_config())
        )

    assert classic.count("GuidelineAnswerResult") >= 1  # the guideline assistant, as before
    assert writing.count("supervisor") == 0 and writing.count("guideline_researcher") == 0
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

    with model_override(team(critic_tools=False).factory):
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
