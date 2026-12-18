"""The personal loan agents on scripted models, with no database: the sub-agents and their code
checks, the Supervisor's tools (parallel calls, a refused finding, the task limit), the checks task
code adds, the fixed tasks when nothing usable came back, and the Critic.

The run log (``logged``) and the tool audit write rows; here they are stood in for, and the
database tests (``tests/db/test_pl_underwriting_agents.py``) cover them.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.common.dossier import Dossier, Fact
from app.agents.common.draft import DraftSpec
from app.agents.common.findings import CodedFinding
from app.agents.common.state import ReportContext, initial_state
from app.agents.config import get_agents_config
from app.agents.personal_banking import supervisor as supervisor_module
from app.agents.personal_banking.case import PlCase, build_case, policy_store, with_no_loan_fits
from app.agents.personal_banking.critic import critic_work
from app.agents.personal_banking.policy_researcher import policy_work
from app.agents.personal_banking.supervisor import ResearchFailed, make_research_node
from app.agents.personal_banking.tasks import TaskBook
from app.agents.personal_banking.whatif_analyst import whatif_work
from app.agents.tools.output import ToolError
from app.db.enums import ReviewPriority
from app.llm.checks import decision_words
from app.llm.models import model_override
from app.prompts.schemas.reports import PlDraft
from app.services.personal_loan import Inputs
from app.services.report_writer import FindingDraft
from tests.agents.fakes import ScriptedChatModel, call, make_context, reply, script

PASSAGE = "cp-v09.s9.3"
NOTE = {
    "references": [
        {"passage_id": PASSAGE, "summary": "The section limits borrowing.", "quote": None},
        {"passage_id": "cp-v09.s19", "summary": "Never opened.", "quote": None},
    ],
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
INPUTS = Inputs(
    reference_date=date(2025, 6, 2),
    amount=Decimal("12000"),
    term_months=48,
    purpose="vehicle",
    date_of_birth=date(1990, 1, 1),
    resident=True,
    employment_type="permanent",
    months_employed=48,
    household_size=1,
    gross_income=Decimal("5000"),
    net_income=Decimal("4000"),
    housing_cost=Decimal("800"),
    debt_payments=Decimal("1900"),
    credit_score=750,
)


def finding(number: int, code: str, title: str) -> CodedFinding:
    draft = FindingDraft(
        ReviewPriority.ATTENTION, title, "A detail.", [{"type": "rule", "id": code}]
    )
    return CodedFinding(f"F{number}", code, draft, code)


def make_case() -> PlCase:
    findings = [
        finding(1, "R-05", "Debt service ratio: outside policy"),
        finding(2, "check.employer", "The employer check is not recorded yet"),
    ]
    dossier = Dossier(uuid.uuid4(), "PL-1", "underwriting", "A borrower")
    dossier.facts.append(Fact("pl.debt_service_ratio", "debt service ratio", "38.00%", "x"))
    return build_case(dossier, findings, INPUTS)


def models(**by_task: ScriptedChatModel) -> Callable[[str, str | None], ScriptedChatModel]:
    def factory(task: str, provider: str | None = None) -> ScriptedChatModel:
        return by_task[task]

    return factory


def researcher(*notes: dict[str, Any]) -> ScriptedChatModel:
    """Reads the passage, then answers; once for each note."""
    turns: list[Any] = []
    for note in notes:
        turns += [
            reply(calls=[call("get_passage", {"passage_id": PASSAGE})]),
            reply(text=json.dumps(note)),
        ]
    return script(*turns)


def analyst() -> ScriptedChatModel:
    return script(
        reply(calls=[call("loan_what_if", {"amount": 5000, "term_months": 48})]),
        reply(text=json.dumps(SCENARIOS)),
    )


# --- the sub-agents ----------------------------------------------------------------------------


async def test_the_policy_researcher_cites_only_what_a_tool_returned_and_no_figure_of_its_own() -> (
    None
):
    case = make_case()
    ctx = make_context(store=policy_store())
    task = {"findings": ["F1"], "agent": "guideline_researcher", "ask": "What limits borrowing?"}
    with model_override(models(guideline_researcher=researcher(NOTE))):
        output, info = await policy_work(ctx, task, case=case)
    assert [r["passage_id"] for r in output["references"]] == [PASSAGE]
    assert output["facts_to_check"] == [] and output["gaps"] == []  # the figures were not given
    reasons = {r["reason"] for r in output["removed"]}
    assert "cites a passage no tool returned" in reasons
    assert "a figure that was not given" in reasons
    assert (output["steps"], output["tool_calls"]) == (2, 1)
    assert info["prompt_id"] == "pl-researcher@3" and info["input_tokens"] > 0


async def test_the_what_if_analyst_describes_the_tools_figures_and_code_adds_the_open_checks() -> (
    None
):
    case = make_case()
    ctx = make_context(store=policy_store())
    task = {"findings": ["F1"], "agent": "whatif_analyst", "ask": "Try a smaller amount."}
    with model_override(models(whatif_analyst=analyst())):
        output, info = await whatif_work(ctx, task, case=case)
    (scenario,) = output["scenarios"]
    assert [f["ref"] for f in scenario["figures"]] == [
        "what_if.1.instalment",
        "what_if.1.debt_service_ratio",
        "what_if.1.checks_not_within",
    ]
    assert all(f["working"] for f in scenario["figures"])
    assert ctx.computed_numbers  # the tool's figures may be cited
    assert info["prompt_id"] == "pl-whatif-analyst@2"


async def test_the_what_if_tool_answers_a_call_with_no_change_as_an_error_the_model_can_read() -> (
    None
):
    case = make_case()
    ctx = make_context(store=policy_store())
    model = script(
        reply(calls=[call("loan_what_if", {})]),
        reply(text=json.dumps({"scenarios": []})),
    )
    task = {"findings": ["F1"], "agent": "whatif_analyst", "ask": "Try something."}
    with model_override(models(whatif_analyst=model)):
        output, _ = await whatif_work(ctx, task, case=case)
    assert output["scenarios"] == []
    seen = [m.text for m in model.calls_seen[1] if getattr(m, "name", "") == "loan_what_if"]
    assert seen == ["give an amount, a term_months or both"]


async def test_the_critic_cannot_overrule_the_code_checks() -> None:
    spec = DraftSpec(
        task="underwriting_writer",
        prompt_id="pl-writer@2",
        output_model=PlDraft,
        variables=lambda fixes: {},
        evidence="- pl.debt_service_ratio | 38.00%",
        allowed=set(),
    )
    ctx = ReportContext(
        session=SimpleNamespace(),  # type: ignore[arg-type]
        run=SimpleNamespace(case_id=uuid.uuid4(), id=uuid.uuid4()),  # type: ignore[arg-type]
        config=get_agents_config(),
        store=policy_store(),
        make_spec=lambda research: spec,
        finalize=None,  # type: ignore[arg-type]
        critic=critic_work,
        dossier=make_case().dossier,
    )
    issues = [{"where": "summary", "problem": "decision wording"}]
    model = script(
        reply(calls=[call("lookup_evidence", {"ref": "pl.debt_service_ratio"})]),
        reply(text='{"verdict": "pass", "fixes": []}'),
    )
    with model_override(models(critic=model)):
        verdict, info = await critic_work(ctx, spec, {"summary": "x"}, issues)
    assert verdict["verdict"] == "fix" and verdict["code_checks"] == issues
    assert verdict["tool_calls"] == 1 and info["prompt_id"] == "pl-critic@4"


# --- the Supervisor's tasks --------------------------------------------------------------------


def test_the_book_refuses_an_unknown_finding_a_repeat_and_a_task_over_the_limit() -> None:
    book = TaskBook(known={"F1", "F2"}, limit=2)
    first = book.reserve("guideline_researcher", ["F1", "F1"], "  What limits   borrowing? ")
    assert first == {"findings": ["F1"], "agent": "guideline_researcher", "ask": first["ask"]}
    with pytest.raises(ToolError, match="no such finding: F9"):
        book.reserve("guideline_researcher", ["F1", "F9"], "Anything")
    with pytest.raises(ToolError, match="already asked"):
        book.reserve("guideline_researcher", ["F2"], first["ask"].upper())
    book.reserve("whatif_analyst", ["F1"], first["ask"])  # another agent may be asked the same
    with pytest.raises(ToolError, match="at most 2 research tasks"):
        book.reserve("whatif_analyst", ["F2"], "One more")
    assert len(book.tasks) == 2 and len(book.dropped) == 3


@pytest.fixture
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run log and the tool audit write rows: not here."""

    async def plain(
        session: Any, run: Any, agent: Any, work: Any, failed: dict[str, str], **kwargs: Any
    ) -> Any:
        try:
            output, _ = await work()
        except Exception as exc:
            failed[kwargs.get("label") or agent.value] = type(exc).__name__
            return None
        return output

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr("app.agents.common.escalate.logged", plain)
    monkeypatch.setattr(supervisor_module, "logged", plain)
    monkeypatch.setattr("app.agents.middleware.report_writer.record_tool_call", nothing)


def report_context(case: PlCase) -> ReportContext:
    return ReportContext(
        session=SimpleNamespace(),  # type: ignore[arg-type]
        run=SimpleNamespace(case_id=uuid.uuid4(), id=uuid.uuid4()),  # type: ignore[arg-type]
        config=get_agents_config(),
        store=policy_store(),
        make_spec=lambda research: None,  # type: ignore[arg-type,return-value]
        finalize=None,  # type: ignore[arg-type]
        critic=critic_work,
        dossier=case.dossier,
    )


async def research(case: PlCase, **by_task: ScriptedChatModel) -> dict[str, Any]:
    ctx = report_context(case)
    node = make_research_node(case)
    with model_override(models(**by_task)):
        state = await node(initial_state(None, {}), SimpleNamespace(context=ctx))
    return state  # type: ignore[no-any-return]


async def test_the_supervisor_asks_both_sub_agents_in_one_turn_and_code_adds_the_checks_task(
    no_database: None,
) -> None:
    case = make_case()
    supervisor = script(
        reply(
            calls=[
                call("ask_policy_researcher", {"findings": ["F1"], "ask": "What limits it?"}),
                call("ask_whatif_analyst", {"findings": ["F1"], "ask": "Try a smaller amount."}),
                call("ask_policy_researcher", {"findings": ["F9"], "ask": "No such finding."}),
            ]
        ),
        reply(calls=[call("coverage")]),
        "The research is done.",
    )
    state = await research(
        case,
        supervisor=supervisor,
        guideline_researcher=researcher(NOTE, NOTE),  # the Supervisor's task, then code's
        whatif_analyst=analyst(),
    )
    merged = state["research"]
    assert merged["plan"]["source"] == "supervisor"
    assert [(t["agent"], t["findings"]) for t in merged["plan"]["tasks"]] == [
        ("guideline_researcher", ["F1"]),
        ("whatif_analyst", ["F1"]),
        ("guideline_researcher", ["F2"]),  # the employer check, added by code
    ]
    assert merged["plan"]["added_for"] == ["F2"]
    assert [r["passage_id"] for r in merged["references"]] == [PASSAGE]
    assert merged["references"][0]["for"] == ["F1", "F2"]
    assert len(merged["what_if"]) == 1 and state["failed"] == {}
    # What the Supervisor was told: IDs and counts, and the refused finding.
    told = [m.text for m in supervisor.calls_seen[1] if getattr(m, "name", None)]
    assert any("1 passages cited (cp-v09.s9.3)" in t for t in told)
    assert any("no such finding: F9" in t for t in told)
    assert any("what-if analyst for F1: 1 scenarios" in t for t in told)
    last = [m.text for m in supervisor.calls_seen[2] if getattr(m, "name", None) == "coverage"]
    assert last == ["every finding asked about has a supporting passage. Tasks asked so far: 2."]


async def test_when_the_supervisor_asks_nothing_the_fixed_tasks_run_and_code_adds_the_checks_task(
    no_database: None,
) -> None:
    case = make_case()
    state = await research(
        case,
        supervisor=script("Nothing needs a closer look."),
        guideline_researcher=researcher(NOTE, NOTE),
    )
    plan = state["research"]["plan"]
    assert plan["source"] == "default"
    assert [t["findings"] for t in plan["tasks"]] == [["F1"], ["F2"]]
    assert plan["tasks"][0]["ask"] == (
        "What does the policy say about this: Debt service ratio: outside policy?"
    )


async def test_a_supervisor_that_fails_is_recorded_and_the_fixed_tasks_still_run(
    no_database: None,
) -> None:
    case = make_case()
    state = await research(
        case,
        supervisor=script(RuntimeError("no model")),
        guideline_researcher=researcher(NOTE, NOTE),
    )
    assert state["failed"] == {"supervisor": "AgentModelError"}
    assert state["research"]["plan"]["source"] == "default"


async def test_when_every_task_fails_there_is_no_research_and_the_researcher_is_marked_failed(
    no_database: None,
) -> None:
    case = make_case()
    broken = script(*[RuntimeError("down")] * 4)
    state = await research(case, supervisor=script("done"), guideline_researcher=broken)
    assert state["research"] is None
    assert state["failed"]["researcher"] == ResearchFailed.__name__
    assert state["failed"]["guideline_researcher:F1"] == "AgentModelError"


async def test_coverage_lists_the_findings_asked_about_that_still_have_no_passage(
    no_database: None,
) -> None:
    case = make_case()
    nothing = {"references": [], "facts_to_check": [], "gaps": ["No rule found."]}
    supervisor = script(
        reply(
            calls=[call("ask_policy_researcher", {"findings": ["F1"], "ask": "What limits it?"})]
        ),
        reply(calls=[call("coverage", {})]),
        "Done.",
    )
    await research(case, supervisor=supervisor, guideline_researcher=researcher(nothing, NOTE))
    told = [m.text for m in supervisor.calls_seen[2] if getattr(m, "name", None) == "coverage"]
    assert told == ["no supporting passage yet for: F1. Tasks asked so far: 1."]


# --- when no loan fits: made by code, whatever the analyst was asked ----------------------------

# Money left each month is below the minimum even on the smallest loan the policy allows.
TIGHT = replace(
    INPUTS,
    amount=Decimal("8000"),
    term_months=36,
    gross_income=Decimal("3000"),
    net_income=Decimal("2500"),
    housing_cost=Decimal("600"),
    living_costs=Decimal("1927.56"),
    debt_payments=Decimal("520"),
)


def tight_case(code: str = "R-RESIDUAL") -> PlCase:
    findings = [
        finding(1, code, "Money left each month: outside policy"),
        finding(2, "check.employer", "x"),
    ]
    dossier = Dossier(uuid.uuid4(), "PL-1", "underwriting", "A borrower")
    return build_case(dossier, findings, TIGHT)


def test_code_says_when_not_even_the_smallest_loan_brings_a_check_within_policy() -> None:
    scenario = tight_case().no_loan_fits

    assert scenario is not None
    assert scenario["findings"] == ["F1"]
    assert scenario["label"] == "the smallest loan the policy allows, on its longest term"
    assert scenario["explanation"].startswith(
        "Even the smallest loan the policy allows, BBD 1,000.00 over 84 months, still leaves a "
        "check not within policy. Money left each month: BBD -"
    )
    assert scenario["explanation"].endswith("No choice of amount or term changes that.")
    assert not decision_words(scenario["explanation"]) and not decision_words(scenario["label"])
    refs = [f["ref"] for f in scenario["figures"]]
    assert refs == [
        "what_if.limit.terms",
        "what_if.limit.instalment",
        "what_if.limit.residual_income",
        "what_if.limit.checks_not_within",
    ]
    residual = next(f for f in scenario["figures"] if f["ref"].endswith("residual_income"))
    assert residual["working"].startswith("2,500.00 - 520.00 - ")  # the working is shown


def test_code_says_nothing_when_a_smaller_loan_would_do_or_no_finding_is_about_it() -> None:
    roomy = replace(TIGHT, net_income=Decimal("4800"), gross_income=Decimal("6000"))
    dossier = Dossier(uuid.uuid4(), "PL-1", "underwriting", "A borrower")
    findings = [finding(1, "R-RESIDUAL", "Money left each month: outside policy")]

    assert build_case(dossier, findings, roomy).no_loan_fits is None
    assert tight_case(code="R-05").no_loan_fits is None  # no finding of the file is about it


async def test_the_research_always_carries_it_even_when_the_supervisor_never_asks_the_analyst(
    no_database: None,
) -> None:
    case = tight_case()
    state = await research(
        case,
        supervisor=script("Nothing needs a closer look."),
        guideline_researcher=researcher(NOTE, NOTE),
    )

    assert state["research"]["what_if"] == [case.no_loan_fits]


def test_code_adds_the_sentence_to_a_summary_that_leaves_it_out_and_only_then() -> None:
    scenario = tight_case().no_loan_fits
    assert scenario is not None
    narrative = {"summary": "A loan was asked for.", "strengths": []}

    added = with_no_loan_fits(narrative, scenario)

    assert added["summary"] == (
        "A loan was asked for. Even the smallest loan the policy allows, BBD 1,000.00 over 84 "
        "months, still leaves money left each month not within policy; no choice of amount or "
        "term changes that."
    )
    assert added["strengths"] == [] and narrative["summary"] == "A loan was asked for."
    assert not decision_words(added["summary"])
    said = {"summary": "The smallest loan the policy allows still fails."}
    assert with_no_loan_fits(said, scenario) is said  # the Writer said it: left as written
    assert (
        with_no_loan_fits(narrative, None) is narrative
    )  # a smaller loan could fit: nothing added
