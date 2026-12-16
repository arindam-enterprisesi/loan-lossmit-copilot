"""The agents' tools: ``@tool`` functions, typed, read-only, case-scoped and safe for a model.

Each tool is called the way an agent calls it: with a tool call whose args carry the arguments, plus
the ``ToolRuntime`` that ``ToolNode`` injects (``run`` below). The model reads the text; the
``ToolOutput`` is the artifact the middleware audits. A tool raises ``ToolError`` for a problem the
model may read and fix. Every figure a tool computes comes from code with its working (rule 1),
every result names the evidence it came from (rule 2), and text that came from a document or a
guideline cannot close the tag it sits in (rule 5). Running a tool safely (never raising into the
loop, cutting long results, the audit row) is the middleware's job and is tested there.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from app.agents.common.dossier import Dossier, Fact, FlagGroup
from app.agents.config import get_agents_config
from app.agents.tools import (
    ALL_TOOLS,
    ToolContext,
    ToolError,
    ToolOutput,
    check_wording,
    get_passage,
    lookup_evidence,
    search_passages,
    what_if,
)
from app.rag import meaning
from app.rag.store import build_store, get_rag_store
from app.rag.vectors import MemoryVectorRepository
from app.services import asset_runs
from app.services.assets import WhatIfResult
from app.services.calculations import Calc
from tests.rag.fakes import FakeEmbeddings, lexical_store, meaning_gateway


def make_ctx(**changes: Any) -> ToolContext:
    values: dict[str, Any] = {
        "session": cast(Any, SimpleNamespace()),  # the tools under test here never touch it
        "case_id": uuid.uuid4(),
        "config": get_agents_config(),
        "store": get_rag_store(),
    }
    values.update(changes)
    return ToolContext(**values)


@dataclass(frozen=True)
class Done:
    """What a tool call gave back: the text the model reads and the artifact the code reads."""

    text: str
    output: ToolOutput


async def run(tool: BaseTool, ctx: ToolContext, **arguments: Any) -> Done:
    """Call a tool as the agent's ToolNode does: a tool call with the runtime beside its args."""
    runtime = ToolRuntime(
        state=None,
        context=ctx,
        config={},
        stream_writer=lambda _: None,
        tool_call_id="call_1",
        store=None,
    )
    message = await tool.ainvoke(
        {
            "type": "tool_call",
            "name": tool.name,
            "id": "call_1",
            "args": {**arguments, "runtime": runtime},
        }
    )
    assert isinstance(message.artifact, ToolOutput)
    return Done(str(message.content), message.artifact)


def dossier() -> Dossier:
    return Dossier(
        case_id=uuid.uuid4(),
        case_ref="LP-1001",
        pillar="underwriting",
        borrower="Daniel Reyes",
        facts=[
            Fact("assets.dti", "DTI", "44.70%", "(1,980.00 + 693.00) / 5,980.00 = 44.70%"),
            Fact("assets.funds_shortfall", "Funds shortfall", "27,273.68", "36,500.00 - 9,226.32"),
        ],
        flags=[
            FlagGroup(
                "AL-W105",
                "warning",
                ("Documented assets of 9,226.32 are 27,273.68 short of the 36,500.00 needed.",),
                (uuid.uuid4(),),
                (),
            )
        ],
        gaps=[Fact("checklist.w2_two_years", "Two years of W-2s", "1 of 2 received")],
    )


# --- the tools as a whole ----------------------------------------------------------------------


def test_every_tool_the_agents_have_is_named_described_and_typed() -> None:
    assert {t.name for t in ALL_TOOLS} == {
        "search_passages",
        "get_passage",
        "what_if",
        "lookup_evidence",
        "check_wording",
        "get_waterfall_option",
        "get_hardship_profile",
        "get_case_facts",
        "rules_what_if",
        "check_option_claims",
    }
    for tool in ALL_TOOLS:
        assert len(tool.description) > 20
        assert "runtime" not in tool.args  # the model never fills in the runtime


def test_a_tool_returns_its_text_and_its_audited_artifact() -> None:
    assert all(t.response_format == "content_and_artifact" for t in ALL_TOOLS)


# --- guideline search --------------------------------------------------------------------------


async def test_search_finds_passages_and_remembers_which_ones_the_model_has_seen() -> None:
    ctx = make_ctx()

    done = await run(search_passages, ctx, query="Which large deposits need a documented source?")

    ids = done.output.evidence_refs
    assert ids and all(i in done.text for i in ids)
    assert ctx.retrieved == set(ids)  # citation integrity: only these may be cited later
    assert done.output.data["passages"][0]["id"] == ids[0]
    assert done.output.summary.startswith(f"{len(ids)} passage")


async def test_search_with_no_match_says_so_and_is_not_an_error() -> None:
    ctx = make_ctx()

    done = await run(search_passages, ctx, query="zzqx wvut plorp")

    assert "no supporting passage found" in done.text
    assert ctx.retrieved == set()


async def test_search_respects_the_source_set_and_top_k() -> None:
    ctx = make_ctx()

    done = await run(
        search_passages,
        ctx,
        query="How long does a servicer have to evaluate a complete application?",
        source_set="regulation_x",
        top_k=2,
    )

    assert 1 <= len(done.output.evidence_refs) <= 2
    assert all(i.startswith("reg-x-1024-41.") for i in done.output.evidence_refs)


async def test_search_excerpts_are_capped_and_cannot_close_a_tag() -> None:
    ctx = make_ctx()

    done = await run(search_passages, ctx, query="large deposit source")

    for block in done.text.split("\n\n"):
        assert len(block) <= ctx.config.tools.max_passage_chars + 300  # the heading line is extra
    assert "</passages>" not in done.text and "</document>" not in done.text


async def test_search_refuses_an_unknown_source_set_or_a_top_k_out_of_range() -> None:
    for bad in ({"source_set": "everything"}, {"top_k": 0}, {"top_k": 50}, {"query": "hi"}):
        arguments = {"query": "large deposit source", **bad}
        with pytest.raises(ValidationError):
            await run(search_passages, make_ctx(), **arguments)


async def test_a_bad_argument_names_the_field_and_the_error_can_leave_the_value_out() -> None:
    with pytest.raises(ValidationError) as caught:
        await run(search_passages, make_ctx(), query=["SECRET-123"])

    problems = caught.value.errors(include_input=False, include_url=False)
    assert [p["loc"] for p in problems] == [("query",)]
    assert "SECRET-123" not in str(problems)


async def test_get_passage_returns_the_whole_passage_and_marks_it_seen() -> None:
    store = get_rag_store()
    passage_id = store.passage_ids()[0]
    ctx = make_ctx()

    done = await run(get_passage, ctx, passage_id=passage_id)

    wanted = store.passage(passage_id)
    assert wanted is not None
    assert wanted.heading in done.text
    assert done.output.evidence_refs == (passage_id,)
    assert ctx.retrieved == {passage_id}


async def test_get_passage_with_an_unknown_id_is_an_error_the_model_can_read() -> None:
    ctx = make_ctx()

    with pytest.raises(ToolError, match="no passage"):
        await run(get_passage, ctx, passage_id="made.up.1")

    assert ctx.retrieved == set()  # a made-up ID never becomes citable


# --- what if -----------------------------------------------------------------------------------


def calc(name: str, value: str, unit: str, working: str) -> Calc:
    return Calc(name, Decimal(value), unit, "", {}, working, "test-config")


def stored_what_if(unmatched: list[str] | None = None) -> WhatIfResult:
    return WhatIfResult(
        changed={"loan_amount": "320000.00", "drop_obligations": "Harbor Retail Card"},
        calcs=[
            calc("dti", "0.4411", "ratio", "(1,980.00 + 658.00) / 5,980.00 = 44.11%"),
            calc("ltv", "0.8", "ratio", "320,000.00 / 400,000.00 = 80.00%"),
        ],
        unmatched=unmatched or [],
    )


async def test_what_if_returns_each_figure_with_its_working_and_the_figures_it_computed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake(session: Any, case_id: Any, changes: Any, **kwargs: Any) -> WhatIfResult:
        seen["changes"] = changes
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    ctx = make_ctx()

    done = await run(what_if, ctx, loan_amount="320000.00", drop_obligations=["Harbor Retail Card"])

    assert seen["changes"].loan_amount == Decimal("320000.00")
    assert seen["changes"].drop_obligations == ("Harbor Retail Card",)
    assert "dti | 44.11% | (1,980.00 + 658.00) / 5,980.00 = 44.11%" in done.text
    assert done.output.data["figures"]["dti"] == {
        "value": "44.11%",
        "unit": "ratio",
        "working": "(1,980.00 + 658.00) / 5,980.00 = 44.11%",
    }
    assert done.output.evidence_refs == ("what_if.1.dti", "what_if.1.ltv")
    assert done.output.data["scenario"] == 1
    # The figures code computed come back as numbers, so the middleware lets them be cited;
    # nothing else is allowed by this call.
    assert {Decimal("44.11"), Decimal("1980.00"), Decimal("658.00")} <= done.output.numbers
    assert Decimal("45.00") not in done.output.numbers


async def test_what_if_reports_an_obligation_that_matched_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if(unmatched=["Nobody Bank"])

    monkeypatch.setattr(asset_runs, "what_if", fake)

    done = await run(what_if, make_ctx(), drop_obligations=["Nobody Bank"])

    assert "Nobody Bank" in done.text and "matched no" in done.text


async def test_what_if_with_no_finished_analysis_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asset_runs, "what_if", none)

    with pytest.raises(ToolError, match="no finished asset analysis"):
        await run(what_if, make_ctx(), loan_amount="1000")


async def test_what_if_with_nothing_to_change_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the service must not be called with nothing to try")

    monkeypatch.setattr(asset_runs, "what_if", never)

    with pytest.raises(ToolError, match="at least one change"):
        await run(what_if, make_ctx())


@pytest.mark.parametrize(
    "bad", [{"loan_amount": "-5"}, {"loan_amount": "lots"}, {"drop_obligations": "Harbor"}]
)
async def test_what_if_refuses_arguments_that_are_not_amounts(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        await run(what_if, make_ctx(), **bad)


# --- evidence lookup and the wording check -----------------------------------------------------


async def test_lookup_returns_a_stored_figure_with_its_working() -> None:
    ctx = make_ctx(dossier=dossier())

    done = await run(lookup_evidence, ctx, ref="assets.dti")

    assert "assets.dti | DTI | 44.70% | (1,980.00 + 693.00) / 5,980.00 = 44.70%" in done.text
    assert done.output.evidence_refs == ("assets.dti",)
    assert done.output.data["value"] == "44.70%"


async def test_lookup_finds_a_flag_by_its_code_and_a_checklist_gap_by_its_ref() -> None:
    ctx = make_ctx(dossier=dossier())

    flag = await run(lookup_evidence, ctx, ref="AL-W105")
    gap = await run(lookup_evidence, ctx, ref="checklist.w2_two_years")

    assert "27,273.68 short" in flag.text
    assert "1 of 2 received" in gap.text


async def test_lookup_of_a_ref_that_does_not_exist_is_an_error_not_an_invention() -> None:
    ctx = make_ctx(dossier=dossier())

    with pytest.raises(ToolError, match="no stored result"):
        await run(lookup_evidence, ctx, ref="assets.fico")


async def test_lookup_without_a_dossier_is_refused() -> None:
    with pytest.raises(ToolError, match="no case dossier"):
        await run(lookup_evidence, make_ctx(), ref="assets.dti")


async def test_the_wording_check_passes_clean_text_with_stored_figures() -> None:
    d = dossier()
    ctx = make_ctx(dossier=d, allowed_numbers=d.allowed_numbers())

    done = await run(check_wording, ctx, text="The DTI is 44.70% against the review level.")

    assert "no decision wording" in done.text
    assert done.output.data == {"blocked_words": [], "unverified_figures": []}


async def test_the_wording_check_finds_decision_words_and_figures_that_are_not_stored() -> None:
    d = dossier()
    ctx = make_ctx(dossier=d, allowed_numbers=d.allowed_numbers())

    done = await run(
        check_wording, ctx, text="The borrower is approved. The DTI is 43.9% and you qualify."
    )

    assert set(done.output.data["blocked_words"]) >= {"approved", "qualify"}
    assert "43.9" in done.output.data["unverified_figures"]
    assert "approved" in done.text and "43.9" in done.text


async def test_the_wording_check_allows_a_figure_a_tool_computed_this_run() -> None:
    d = dossier()
    ctx = make_ctx(
        dossier=d, allowed_numbers=d.allowed_numbers(), computed_numbers={Decimal("44.11")}
    )

    done = await run(check_wording, ctx, text="With the card paid off the DTI is 44.11%.")

    assert done.output.data["unverified_figures"] == []


def test_the_audit_trail_keeps_the_length_of_the_checked_text_not_the_text() -> None:
    audit = (check_wording.metadata or {})["audit"]
    text = "Daniel Reyes earns 5,980.00 a month."

    assert audit({"text": text}) == {"length": len(text)}


async def test_each_what_if_is_its_own_numbered_scenario_so_refs_never_collide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    ctx = make_ctx()

    first = await run(what_if, ctx, loan_amount="300000")
    second = await run(what_if, ctx, loan_amount="310000")

    assert first.output.evidence_refs[0] == "what_if.1.dti"
    assert second.output.evidence_refs[0] == "what_if.2.dti"
    assert "Scenario 2" in second.text and "what_if.2.dti | 44.11%" in second.text
    assert next(ctx.scenario_numbers) == 3


async def test_agents_sharing_a_run_never_give_two_scenarios_one_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    one, other = make_ctx(), make_ctx()
    other.scenario_numbers = one.scenario_numbers  # as the agents of one run are set up

    first = await run(what_if, one, loan_amount="300000")
    second = await run(what_if, other, loan_amount="310000")

    assert first.output.evidence_refs[0] == "what_if.1.dti"
    assert second.output.evidence_refs[0] == "what_if.2.dti"


# --- search by meaning through the tool --------------------------------------------------------

PAYCHECK = "How old can a paycheck slip be?"
PAY_STUB = "fnma-sg.B3-3.1-02"


async def meaning_ctx(similarities: dict[str, float]) -> ToolContext:
    # The fake keys on a passage's whole embedded text, so embed it whole (shipped: "sentences").
    base = get_rag_store().config
    store = build_store(config=base.model_copy(update={"passage_text": "titled"}))
    fake = FakeEmbeddings(similarities)
    await meaning.prepare(store, meaning_gateway(fake), MemoryVectorRepository())
    return make_ctx(store=store)


async def test_search_passages_returns_and_records_a_passage_found_by_meaning() -> None:
    ctx = await meaning_ctx({"| B3-3.1-02 ": 0.5})

    done = await run(search_passages, ctx, query=PAYCHECK)

    assert ctx.retrieved == {PAY_STUB}  # so the agent may cite it
    [passage] = done.output.data["passages"]
    assert passage["found_by"] == ["meaning"] and passage["similarity"] == 0.5
    assert done.output.summary == f"1 passage [hybrid]: {PAY_STUB} (meaning 0.50)"


async def test_the_search_summary_holds_scores_and_never_text() -> None:
    ctx = await meaning_ctx({"": 0.9})

    done = await run(search_passages, ctx, query="overtime income")

    summary = done.output.summary
    assert "[hybrid]: " in summary and "meaning 0.90" in summary and "words " in summary
    assert "overtime" not in summary.lower()


async def test_the_search_summary_names_a_section_and_the_keyword_mode() -> None:
    done = await run(
        search_passages,
        make_ctx(store=lexical_store()),
        query="Show me 1024.41(b)",
        source_set="regulation_x",
    )

    assert done.output.summary.startswith(f"{len(done.output.data['passages'])} passage")
    assert "[keyword_only: disabled]: reg-x-1024-41.b (section" in done.output.summary


def test_the_search_tool_keeps_case_details_out_of_queries() -> None:
    # The only guard on what the researcher sends to be embedded (spec FR-012).
    assert "never by the case's figures or names" in " ".join(search_passages.description.split())


async def test_nothing_found_still_says_so_and_names_the_mode() -> None:
    ctx = await meaning_ctx({})

    done = await run(search_passages, ctx, query=PAYCHECK)

    assert done.text == "no supporting passage found"
    assert done.output.summary == "no passages [hybrid]"
