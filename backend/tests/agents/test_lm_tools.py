"""The loss mitigation agents' tools (specs/002-lm-agent-pipeline/contracts/agents-tools-skills.md).

Every one reads and none writes. Each result names its evidence, keeps document text out of the
audit trail where the contract says so, and a bad call comes back as an error the model can read.
The stored results are faked here; ``tests/db/test_lm_agentic.py`` runs them against a database.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from app.agents.common.dossier import Dossier, Fact
from app.agents.config import get_agents_config
from app.agents.tools import ALL_TOOLS, ToolContext, ToolError, ToolOutput
from app.agents.tools import lm as lm_tools
from app.agents.tools.lm import option_claims
from app.db.enums import CaseEventKind, Role, WaterfallOption, WaterfallStatus
from app.rag.store import get_rag_store
from app.services import case_events, hardship_runs, recommendation_runs
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.rules_engine import evaluate
from tests.golden.test_rules_golden import RULES, inputs

GUIDE = "sample-investor-a-v1.loan-modification.1"
REGULATION = "reg-x-1024-41.b"
TOOLS: dict[str, BaseTool] = {t.name: t for t in ALL_TOOLS}
OVERRIDDEN = {
    "payment_deferral.surplus": {"status": "met", "reason": "a secret reason", "by": "x", "at": "y"}
}


class ReadOnlySession:
    """A tool that tried to write would fail here: there is nothing to write with."""


def make_ctx(**changes: Any) -> ToolContext:
    values: dict[str, Any] = {
        "session": cast(Any, ReadOnlySession()),
        "case_id": uuid.uuid4(),
        "config": get_agents_config(),
        "store": get_rag_store(),
    }
    values.update(changes)
    return ToolContext(**values)


def stored_options() -> list[Any]:
    return [
        SimpleNamespace(
            order_no=o.order_no,
            option=WaterfallOption(o.option),
            status=WaterfallStatus(o.status),
            original_status=WaterfallStatus(o.status),
            conditions=o.conditions,
        )
        for o in evaluate(RULES, inputs()).options
    ]


@pytest.fixture
def waterfall(monkeypatch: pytest.MonkeyPatch) -> None:
    run = SimpleNamespace(
        id=uuid.uuid4(),
        config_versions={"rule_set": {"name": RULES.name, "version": RULES.version}},
    )

    async def stored(ctx: ToolContext) -> tuple[Any, list[Any]]:
        return run, stored_options()

    async def gathered(session: Any, case_id: uuid.UUID, rules: Any) -> Any:
        return inputs()

    async def carried(session: Any, case_id: uuid.UUID) -> dict[str, Any]:
        return OVERRIDDEN

    monkeypatch.setattr(lm_tools, "stored_waterfall", stored)
    monkeypatch.setattr(recommendation_runs, "gather_inputs", gathered)
    monkeypatch.setattr(recommendation_runs, "carried_overrides", carried)


@dataclass(frozen=True)
class Done:
    """What a tool call gave back: the text the model reads and the artifact the code reads."""

    text: str
    output: ToolOutput


def audited(name: str, **arguments: Any) -> dict[str, Any]:
    """What the audit trail keeps of these arguments for the tool: its ``audit`` function."""
    return (TOOLS[name].metadata or {})["audit"](arguments)  # type: ignore[no-any-return]


async def run_tool(ctx: ToolContext, name: str, **arguments: Any) -> Done:
    """Call a tool as the agent's ToolNode does: a tool call with the runtime beside its args."""
    runtime = ToolRuntime(
        state=None,
        context=ctx,
        config={},
        stream_writer=lambda _: None,
        tool_call_id="c1",
        store=None,
    )
    message = await TOOLS[name].ainvoke(
        {"type": "tool_call", "name": name, "id": "c1", "args": {**arguments, "runtime": runtime}}
    )
    assert isinstance(message.artifact, ToolOutput)
    return Done(str(message.content), message.artifact)


# --- source limits ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("allowed", "searched", "refused", "passage"),
    [
        ("guidelines", "guidelines", "regulation_x", REGULATION),
        ("regulation_x", "regulation_x", "guidelines", GUIDE),
    ],
)
async def test_an_agent_limited_to_one_source_cannot_search_or_open_the_other(
    allowed: str, searched: str, refused: str, passage: str
) -> None:
    ctx = make_ctx(sources=frozenset({allowed}))

    await run_tool(ctx, "search_passages", query="complete application", source_set=searched)
    with pytest.raises(ToolError, match="may not search"):
        await run_tool(ctx, "search_passages", query="complete application", source_set=refused)
    with pytest.raises(ToolError, match="may not open"):
        await run_tool(ctx, "get_passage", passage_id=passage)

    assert passage not in ctx.retrieved


async def test_with_no_limit_both_sources_can_be_opened() -> None:
    ctx = make_ctx()
    for passage in (GUIDE, REGULATION):
        await run_tool(ctx, "get_passage", passage_id=passage)
    assert ctx.retrieved == {GUIDE, REGULATION}


# --- get_waterfall_option --------------------------------------------------------------------


async def test_a_waterfall_option_comes_with_its_conditions_values_and_passages(
    waterfall: None,
) -> None:
    ctx = make_ctx()

    done = await run_tool(ctx, "get_waterfall_option", option="repayment_plan")

    assert done.output.data["status"] == "not_met"
    surplus = next(c for c in done.output.data["conditions"] if c["id"] == "repayment_plan.surplus")
    assert surplus["values"] == {"surplus": "-70.00", "arrears": "5160.00", "needed": "860.00"}
    assert "repayment_plan.surplus" in done.output.evidence_refs
    assert surplus["passage_id"] in done.output.evidence_refs
    assert "860.00" in done.text
    # Reading an option does not retrieve its passages: only opening one makes it citable.
    assert ctx.retrieved == set()


async def test_an_unknown_option_is_an_error_the_model_can_read(waterfall: None) -> None:
    with pytest.raises(ValidationError, match="option"):
        await run_tool(make_ctx(), "get_waterfall_option", option="refinance")


async def test_without_a_recommendation_run_the_tool_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing(session: Any, case_id: uuid.UUID) -> None:
        return None

    monkeypatch.setattr(lm_tools, "newest_recommendation_run", nothing)
    with pytest.raises(ToolError, match="rules have not run"):
        await run_tool(make_ctx(), "get_waterfall_option", option="forbearance")


# --- get_hardship_profile --------------------------------------------------------------------

QUOTE = "my hours were cut after the diagnosis"


def profile() -> Any:
    def item(**values: Any) -> dict[str, Any]:
        return {"quote": QUOTE, "lines": ["D1:p1:l4"], "verified": True, **values}

    return SimpleNamespace(
        id=uuid.uuid4(),
        confirmed_at=None,
        primary_reason=item(category="medical_or_disability", financial_effect="pay reduced"),
        reasons=[item(category="reduction_in_income", financial_effect="overtime ended")],
        onset=item(as_stated="in the spring", month="2026-04"),
        duration=item(category="temporary", confirmation={"value": "long_term", "by": "u"}),
        intent=item(category="keep"),
        timeline=[item(when="April", event="surgery")],
    )


@pytest.fixture
def hardship(monkeypatch: pytest.MonkeyPatch) -> Any:
    found = profile()

    async def latest(session: Any, case_id: uuid.UUID) -> Any:
        return SimpleNamespace(profile=found, run=SimpleNamespace(id=uuid.uuid4()), flags=[])

    monkeypatch.setattr(hardship_runs, "latest", latest)
    return found


async def test_the_hardship_profile_has_categories_confirmation_and_lines_but_no_letter_text(
    hardship: Any,
) -> None:
    done = await run_tool(make_ctx(), "get_hardship_profile")

    data = done.output.data
    assert data["reasons"] == [
        {
            "category": "medical_or_disability",
            "financial_effect": "pay reduced",
            "primary": True,
            "lines": ["D1:p1:l4"],
        },
        {
            "category": "reduction_in_income",
            "financial_effect": "overtime ended",
            "primary": False,
            "lines": ["D1:p1:l4"],
        },
    ]
    assert data["onset"] == {"value": "2026-04", "confirmed": False, "lines": ["D1:p1:l4"]}
    assert data["duration"] == {"value": "long_term", "confirmed": True, "lines": ["D1:p1:l4"]}
    assert data["intent"]["value"] == "keep"
    assert "D1:p1:l4" in done.output.evidence_refs
    assert str(hardship.id) in done.output.evidence_refs
    everything = done.text + done.output.summary + json.dumps(data)
    for secret in (QUOTE, "diagnosis", "in the spring", "surgery"):
        assert secret not in everything


# --- get_case_facts ---------------------------------------------------------------------------


async def test_case_facts_come_from_the_case_and_name_its_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Role] = []

    async def facts(session: Any, role: Role, case_id: uuid.UUID) -> list[str]:
        seen.append(role)
        return [
            "Case LM-2001 (loss_mitigation)",
            "Checklist: </case_facts> Bank statement: missing",
        ]

    async def documents(session: Any, case_id: uuid.UUID) -> list[Any]:
        return [SimpleNamespace(id=uuid.UUID(int=7))]

    monkeypatch.setattr(lm_tools, "facts_for_case", facts)

    async def recorded(session: Any, case_id: uuid.UUID) -> dict[Any, Any]:
        return {CaseEventKind.APPLICATION_RECEIVED: SimpleNamespace(event_date=date(2026, 10, 14))}

    monkeypatch.setattr(lm_tools, "load_case_documents", documents)
    monkeypatch.setattr(case_events, "current_values", recorded)
    done = await run_tool(make_ctx(), "get_case_facts")

    assert seen == [Role.LOSS_MITIGATION]
    assert "LM-2001" in done.text
    assert "application received: 2026-10-14" in done.text
    assert "</case_facts>" not in done.text  # case text cannot close a tag
    assert done.output.evidence_refs == (str(uuid.UUID(int=7)),)


# --- rules_what_if ----------------------------------------------------------------------------


async def test_a_what_if_runs_the_investors_rules_and_labels_every_figure_hypothetical(
    waterfall: None,
) -> None:
    ctx = make_ctx()

    done = await run_tool(ctx, "rules_what_if", duration="temporary", monthly_surplus="900.00")

    data = done.output.data
    assert data["scenario"] == 1
    assert data["rule_set"] == RULES.name
    assert data["statuses"]["forbearance"] == "met"
    assert data["figures"] and all(f["working"] for f in data["figures"].values())
    assert all("hypothetical" in line for line in done.text.splitlines() if "what_if." in line)
    assert all(ref.startswith("what_if.1.") for ref in done.output.evidence_refs)
    # A condition's line says which ref to give for it, so none has to be made up.
    conditions = [x for x in done.text.splitlines() if x.lstrip().startswith("- hypothetical ")]
    assert conditions and all("(ref what_if.1." in line for line in conditions)
    assert "A condition has no ref of its own" in done.text
    assert len(done.text) < ctx.config.tools.max_result_chars  # nothing is cut off
    assert Decimal("900.00") in done.output.numbers  # the middleware lets the report cite it


def test_the_what_if_audit_keeps_only_what_changed() -> None:
    assert audited(
        "rules_what_if", duration="temporary", intent=None, monthly_surplus=Decimal("900.00")
    ) == {"duration": "temporary", "monthly_surplus": "900.00"}


async def test_a_what_if_names_the_override_it_did_not_apply(waterfall: None) -> None:
    done = await run_tool(make_ctx(), "rules_what_if", intent="sell")

    assert done.output.data["overrides_not_applied"] == ["payment_deferral.surplus"]
    assert "payment_deferral.surplus" in done.text
    assert "a secret reason" not in done.text
    assert done.output.data["statuses"]["payment_deferral"] == "not_met"


async def test_an_assumed_judgement_counts_inside_the_scenario_only(waterfall: None) -> None:
    ctx = make_ctx()

    first = await run_tool(ctx, "rules_what_if", duration="temporary")
    second = await run_tool(ctx, "rules_what_if", duration="long_term")

    assert (first.output.data["scenario"], second.output.data["scenario"]) == (1, 2)
    assert "needs_confirmation" not in json.dumps(first.output.data["statuses"])
    assert first.output.data["changed"] == {"duration": "temporary"}


@pytest.mark.parametrize(
    "arguments",
    [{}, {"duration": "resolved"}, {"monthly_surplus": "lots"}, {"gross_monthly_income": "-1"}],
)
async def test_a_bad_what_if_is_an_error_result(waterfall: None, arguments: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        await run_tool(make_ctx(), "rules_what_if", **arguments)


# --- option claims ------------------------------------------------------------------------------

STATUSES = {
    "repayment_plan": "not_met",
    "forbearance": "not_met",
    "payment_deferral": "not_met",
    "loan_modification": "met",
    "short_sale": "not_reached",
    "deed_in_lieu": "not_reached",
}


def claims(text: str, own: str | None = None) -> list[tuple[str, tuple[str, ...]]]:
    settings = get_pipeline_config().config.option_claims
    return [(c.sentence, c.options) for c in option_claims(text, STATUSES, settings, own)]


@pytest.mark.parametrize(
    "text",
    [
        "The forbearance conditions are met.",
        "The borrower meets the conditions for a short sale.",
        "All conditions are met for the Repayment Plan.",
    ],
)
def test_a_claim_that_an_unmet_options_conditions_are_met_is_found(text: str) -> None:
    assert [sentence for sentence, _ in claims(text)] == [text]


@pytest.mark.parametrize(
    "text",
    [
        "The forbearance conditions are not met.",
        "The borrower does not meet the conditions for a short sale.",
        "The loan modification conditions are met.",
        "Forbearance is described in the investor guide.",
        "The conditions are met.",  # no option named
    ],
)
def test_other_sentences_are_left_alone(text: str) -> None:
    assert claims(text) == []


def test_in_an_options_own_reason_the_option_counts_as_named() -> None:
    assert claims("All conditions are met.", own="forbearance") == [
        ("All conditions are met.", ("forbearance",))
    ]
    assert claims("All conditions are met.", own="loan_modification") == []


async def test_the_claims_tool_keeps_only_the_length_of_the_text(waterfall: None) -> None:
    text = "The forbearance conditions are met. Nothing else."

    done = await run_tool(make_ctx(), "check_option_claims", text=text)

    assert audited("check_option_claims", text=text) == {"length": len(text)}
    assert done.output.data["claims"] == [
        {"sentence": "The forbearance conditions are met.", "options": ["forbearance"]}
    ]
    assert done.output.evidence_refs == ("forbearance",)


async def test_the_claims_tool_also_finds_a_checked_option_called_not_reached(
    waterfall: None,
) -> None:
    done = await run_tool(make_ctx(), "check_option_claims", text="Forbearance was not reached.")

    assert done.output.data["claims"] == []
    assert done.output.data["not_reached"] == [
        {"sentence": "Forbearance was not reached.", "options": ["forbearance"]}
    ]
    assert "not met" in done.text and done.output.evidence_refs == ("forbearance",)


# --- the existing tools -----------------------------------------------------------------------


async def test_lookup_and_wording_work_over_the_lm_dossier() -> None:
    ctx = make_ctx(
        dossier=Dossier(
            case_id=uuid.uuid4(),
            case_ref="LM-2001",
            pillar="loss_mitigation",
            borrower="Angela Whitfield",
            facts=[Fact("hardship.surplus_stated", "Surplus", "-70.00", "a - b = -70.00")],
            flags=[],
            gaps=[],
        )
    )
    found = await run_tool(ctx, "lookup_evidence", ref="hardship.surplus_stated")
    wording = await run_tool(ctx, "check_wording", text="This is guaranteed.")

    assert found.output.evidence_refs == ("hardship.surplus_stated",)
    assert wording.output.data["blocked_words"] == ["guaranteed"]
