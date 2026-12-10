"""The agents' tools (plan step 4): typed, read-only, case-scoped and safe to hand to a model.

A tool never raises into the loop: a bad call, an unknown tool or a failure comes back to the model
as an error result it can read and correct. Every figure a tool computes comes from code with its
working (rule 1), every result names the evidence it came from (rule 2), and text that came from a
document or a guideline cannot close the tag it sits in (rule 5).
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import BaseModel

from app.agents.config import get_agents_config
from app.agents.dossier import Dossier, Fact, FlagGroup
from app.agents.tools import TOOLS, Tool, ToolContext, ToolError, ToolOutput, execute, tools_for
from app.agents.tools.guidelines import SEARCH_PASSAGES
from app.llm.types import ToolCall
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


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"call_{name}", name=name, arguments=arguments)


# --- the registry and execute ------------------------------------------------------------------


class EchoArgs(BaseModel):
    word: str


async def echo(ctx: ToolContext, args: EchoArgs) -> ToolOutput:
    return ToolOutput(
        text=f"you said {args.word}",
        data={"word": args.word},
        summary="echoed",
        evidence_refs=("echo.1",),
        numbers=frozenset({Decimal("7")}),
    )


ECHO = Tool("echo", "Repeat a word.", EchoArgs, echo)


def test_a_tool_spec_comes_from_its_arguments_model() -> None:
    spec = ECHO.spec()

    assert (spec.name, spec.description) == ("echo", "Repeat a word.")
    assert spec.input_schema["required"] == ["word"]


def test_every_tool_the_agents_have_is_named_described_and_typed() -> None:
    assert set(TOOLS) == {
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
    for name, tool in TOOLS.items():
        assert tool.name == name and len(tool.description) > 20
        assert tool.spec().input_schema["type"] == "object"


def test_tools_for_picks_by_name_and_refuses_a_name_that_does_not_exist() -> None:
    assert list(tools_for("what_if", "get_passage")) == ["what_if", "get_passage"]
    with pytest.raises(KeyError, match="no_such_tool"):
        tools_for("no_such_tool")


async def test_a_good_call_returns_the_tool_text_and_keeps_the_structured_output() -> None:
    ctx = make_ctx()

    done = await execute({"echo": ECHO}, ctx, call("echo", word="loan"))

    assert done.error is None and not done.result.is_error
    assert done.result.call_id == "call_echo" and done.result.content == "you said loan"
    assert done.output is not None and done.output.data == {"word": "loan"}
    assert done.arguments == {"word": "loan"} and done.duration_ms >= 0
    assert ctx.computed_numbers == {Decimal("7")}  # a figure a tool computed may be cited


async def test_an_unknown_tool_is_an_error_result_that_lists_the_tools() -> None:
    done = await execute({"echo": ECHO}, make_ctx(), call("delete_everything"))

    assert done.result.is_error and done.output is None
    assert "unknown tool" in done.result.content and "echo" in done.result.content


async def test_bad_arguments_name_the_field_and_never_echo_the_value() -> None:
    done = await execute({"echo": ECHO}, make_ctx(), call("echo", word=["SECRET-123"]))

    assert done.result.is_error
    assert "word" in done.result.content
    assert "SECRET-123" not in done.result.content and "SECRET-123" not in str(done.error)


async def test_a_tool_that_refuses_gives_its_reason_to_the_model() -> None:
    async def refuses(ctx: ToolContext, args: EchoArgs) -> ToolOutput:
        raise ToolError("no finished asset analysis for this case")

    done = await execute(
        {"echo": Tool("echo", "x", EchoArgs, refuses)}, make_ctx(), call("echo", word="a")
    )

    assert (
        done.result.is_error and done.result.content == "no finished asset analysis for this case"
    )


async def test_a_crash_inside_a_tool_is_reported_by_class_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def breaks(ctx: ToolContext, args: EchoArgs) -> ToolOutput:
        raise RuntimeError("Daniel Reyes SSN 123-45-6789")

    with caplog.at_level(logging.WARNING):
        done = await execute(
            {"echo": Tool("echo", "x", EchoArgs, breaks)}, make_ctx(), call("echo", word="a")
        )

    assert done.result.is_error and "RuntimeError" in done.result.content
    assert "Daniel" not in done.result.content and "123-45" not in done.result.content
    assert "Daniel" not in caplog.text and "123-45" not in caplog.text  # logs hold names, not text


async def test_a_result_longer_than_the_budget_is_cut() -> None:
    async def long_text(ctx: ToolContext, args: EchoArgs) -> ToolOutput:
        return ToolOutput(text="line\n" * 5000)

    ctx = make_ctx()
    done = await execute(
        {"echo": Tool("echo", "x", EchoArgs, long_text)}, ctx, call("echo", word="a")
    )

    assert len(done.result.content) <= ctx.config.tools.max_result_chars
    assert "omitted" in done.result.content


# --- guideline search --------------------------------------------------------------------------


async def test_search_finds_passages_and_remembers_which_ones_the_model_has_seen() -> None:
    ctx = make_ctx()

    done = await execute(
        tools_for("search_passages"),
        ctx,
        call("search_passages", query="Which large deposits need a documented source?"),
    )

    assert done.output is not None and not done.result.is_error
    ids = done.output.evidence_refs
    assert ids and all(i in done.result.content for i in ids)
    assert ctx.retrieved == set(ids)  # citation integrity: only these may be cited later
    assert done.output.data["passages"][0]["id"] == ids[0]
    assert done.output.summary.startswith(f"{len(ids)} passage")


async def test_search_with_no_match_says_so_and_is_not_an_error() -> None:
    ctx = make_ctx()

    done = await execute(
        tools_for("search_passages"), ctx, call("search_passages", query="zzqx wvut plorp")
    )

    assert not done.result.is_error and "no supporting passage found" in done.result.content
    assert ctx.retrieved == set()


async def test_search_respects_the_source_set_and_top_k() -> None:
    ctx = make_ctx()

    done = await execute(
        tools_for("search_passages"),
        ctx,
        call(
            "search_passages",
            query="How long does a servicer have to evaluate a complete application?",
            source_set="regulation_x",
            top_k=2,
        ),
    )

    assert done.output is not None
    assert 1 <= len(done.output.evidence_refs) <= 2
    assert all(i.startswith("reg-x-1024-41.") for i in done.output.evidence_refs)


async def test_search_excerpts_are_capped_and_cannot_close_a_tag() -> None:
    ctx = make_ctx()

    done = await execute(
        tools_for("search_passages"), ctx, call("search_passages", query="large deposit source")
    )

    for block in done.result.content.split("\n\n"):
        assert len(block) <= ctx.config.tools.max_passage_chars + 300  # the heading line is extra
    assert "</passages>" not in done.result.content and "</document>" not in done.result.content


async def test_search_refuses_an_unknown_source_set_or_a_top_k_out_of_range() -> None:
    for bad in ({"source_set": "everything"}, {"top_k": 0}, {"top_k": 50}, {"query": "hi"}):
        arguments = {"query": "large deposit source", **bad}
        done = await execute(
            tools_for("search_passages"), make_ctx(), call("search_passages", **arguments)
        )
        assert done.result.is_error, bad


async def test_get_passage_returns_the_whole_passage_and_marks_it_seen() -> None:
    store = get_rag_store()
    passage_id = store.passage_ids()[0]
    ctx = make_ctx()

    done = await execute(tools_for("get_passage"), ctx, call("get_passage", passage_id=passage_id))

    wanted = store.passage(passage_id)
    assert wanted is not None and not done.result.is_error
    assert wanted.heading in done.result.content
    assert done.output is not None and done.output.evidence_refs == (passage_id,)
    assert ctx.retrieved == {passage_id}


async def test_get_passage_with_an_unknown_id_is_an_error_the_model_can_read() -> None:
    ctx = make_ctx()

    done = await execute(tools_for("get_passage"), ctx, call("get_passage", passage_id="made.up.1"))

    assert done.result.is_error and "no passage" in done.result.content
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


async def test_what_if_returns_each_figure_with_its_working_and_allows_those_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake(session: Any, case_id: Any, changes: Any, **kwargs: Any) -> WhatIfResult:
        seen["changes"] = changes
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    ctx = make_ctx()

    done = await execute(
        tools_for("what_if"),
        ctx,
        call("what_if", loan_amount="320000.00", drop_obligations=["Harbor Retail Card"]),
    )

    assert not done.result.is_error and done.output is not None
    assert seen["changes"].loan_amount == Decimal("320000.00")
    assert seen["changes"].drop_obligations == ("Harbor Retail Card",)
    assert "dti | 44.11% | (1,980.00 + 658.00) / 5,980.00 = 44.11%" in done.result.content
    assert done.output.data["figures"]["dti"] == {
        "value": "44.11%",
        "unit": "ratio",
        "working": "(1,980.00 + 658.00) / 5,980.00 = 44.11%",
    }
    assert done.output.evidence_refs == ("what_if.1.dti", "what_if.1.ltv")
    assert done.output.data["scenario"] == 1
    # The figures code computed may now be cited; nothing else is allowed by this call.
    assert {Decimal("44.11"), Decimal("1980.00"), Decimal("658.00")} <= ctx.computed_numbers
    assert Decimal("45.00") not in ctx.computed_numbers


async def test_what_if_reports_an_obligation_that_matched_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if(unmatched=["Nobody Bank"])

    monkeypatch.setattr(asset_runs, "what_if", fake)

    done = await execute(
        tools_for("what_if"), make_ctx(), call("what_if", drop_obligations=["Nobody Bank"])
    )

    assert "Nobody Bank" in done.result.content and "matched no" in done.result.content


async def test_what_if_with_no_finished_analysis_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asset_runs, "what_if", none)

    done = await execute(tools_for("what_if"), make_ctx(), call("what_if", loan_amount="1000"))

    assert done.result.is_error and "no finished asset analysis" in done.result.content


async def test_what_if_with_nothing_to_change_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the service must not be called with nothing to try")

    monkeypatch.setattr(asset_runs, "what_if", never)

    done = await execute(tools_for("what_if"), make_ctx(), call("what_if"))

    assert done.result.is_error and "at least one change" in done.result.content


@pytest.mark.parametrize(
    "bad", [{"loan_amount": "-5"}, {"loan_amount": "lots"}, {"drop_obligations": "Harbor"}]
)
async def test_what_if_refuses_arguments_that_are_not_amounts(bad: dict[str, Any]) -> None:
    done = await execute(tools_for("what_if"), make_ctx(), call("what_if", **bad))

    assert done.result.is_error


# --- evidence lookup and the wording check -----------------------------------------------------


async def test_lookup_returns_a_stored_figure_with_its_working() -> None:
    ctx = make_ctx(dossier=dossier())

    done = await execute(
        tools_for("lookup_evidence"), ctx, call("lookup_evidence", ref="assets.dti")
    )

    assert not done.result.is_error and done.output is not None
    assert (
        "assets.dti | DTI | 44.70% | (1,980.00 + 693.00) / 5,980.00 = 44.70%" in done.result.content
    )
    assert done.output.evidence_refs == ("assets.dti",)
    assert done.output.data["value"] == "44.70%"


async def test_lookup_finds_a_flag_by_its_code_and_a_checklist_gap_by_its_ref() -> None:
    ctx = make_ctx(dossier=dossier())

    flag = await execute(tools_for("lookup_evidence"), ctx, call("lookup_evidence", ref="AL-W105"))
    gap = await execute(
        tools_for("lookup_evidence"), ctx, call("lookup_evidence", ref="checklist.w2_two_years")
    )

    assert "27,273.68 short" in flag.result.content
    assert "1 of 2 received" in gap.result.content


async def test_lookup_of_a_ref_that_does_not_exist_is_an_error_not_an_invention() -> None:
    ctx = make_ctx(dossier=dossier())

    done = await execute(
        tools_for("lookup_evidence"), ctx, call("lookup_evidence", ref="assets.fico")
    )

    assert done.result.is_error and "no stored result" in done.result.content


async def test_lookup_without_a_dossier_is_refused() -> None:
    done = await execute(
        tools_for("lookup_evidence"), make_ctx(), call("lookup_evidence", ref="assets.dti")
    )

    assert done.result.is_error


async def test_the_wording_check_passes_clean_text_with_stored_figures() -> None:
    d = dossier()
    ctx = make_ctx(dossier=d, allowed_numbers=d.allowed_numbers())

    done = await execute(
        tools_for("check_wording"),
        ctx,
        call("check_wording", text="The DTI is 44.70% against the review level."),
    )

    assert not done.result.is_error and "no decision wording" in done.result.content
    assert done.output is not None and done.output.data == {
        "blocked_words": [],
        "unverified_figures": [],
    }


async def test_the_wording_check_finds_decision_words_and_figures_that_are_not_stored() -> None:
    d = dossier()
    ctx = make_ctx(dossier=d, allowed_numbers=d.allowed_numbers())

    done = await execute(
        tools_for("check_wording"),
        ctx,
        call("check_wording", text="The borrower is approved. The DTI is 43.9% and you qualify."),
    )

    assert done.output is not None
    assert set(done.output.data["blocked_words"]) >= {"approved", "qualify"}
    assert "43.9" in done.output.data["unverified_figures"]
    assert "approved" in done.result.content and "43.9" in done.result.content


async def test_the_wording_check_allows_a_figure_a_tool_computed_this_run() -> None:
    d = dossier()
    ctx = make_ctx(
        dossier=d, allowed_numbers=d.allowed_numbers(), computed_numbers={Decimal("44.11")}
    )

    done = await execute(
        tools_for("check_wording"),
        ctx,
        call("check_wording", text="With the card paid off the DTI is 44.11%."),
    )

    assert done.output is not None and done.output.data["unverified_figures"] == []


async def test_the_audit_trail_keeps_the_length_of_the_checked_text_not_the_text() -> None:
    done = await execute(
        tools_for("check_wording"),
        make_ctx(dossier=dossier()),
        call("check_wording", text="Daniel Reyes earns 5,980.00 a month."),
    )

    assert done.arguments == {"length": len("Daniel Reyes earns 5,980.00 a month.")}


async def test_each_what_if_is_its_own_numbered_scenario_so_refs_never_collide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    ctx = make_ctx()

    first = await execute(tools_for("what_if"), ctx, call("what_if", loan_amount="300000"))
    second = await execute(tools_for("what_if"), ctx, call("what_if", loan_amount="310000"))

    assert first.output is not None and second.output is not None
    assert first.output.evidence_refs[0] == "what_if.1.dti"
    assert second.output.evidence_refs[0] == "what_if.2.dti"
    assert (
        "Scenario 2" in second.result.content and "what_if.2.dti | 44.11%" in second.result.content
    )
    assert next(ctx.scenario_numbers) == 3


async def test_agents_sharing_a_run_never_give_two_scenarios_one_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> WhatIfResult:
        return stored_what_if()

    monkeypatch.setattr(asset_runs, "what_if", fake)
    one, other = make_ctx(), make_ctx()
    other.scenario_numbers = one.scenario_numbers  # as the agents of one run are set up

    first = await execute(tools_for("what_if"), one, call("what_if", loan_amount="300000"))
    second = await execute(tools_for("what_if"), other, call("what_if", loan_amount="310000"))

    assert first.output is not None and second.output is not None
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

    done = await execute(tools_for("search_passages"), ctx, call("search_passages", query=PAYCHECK))

    assert done.output is not None and done.error is None
    assert ctx.retrieved == {PAY_STUB}  # so the agent may cite it
    [passage] = done.output.data["passages"]
    assert passage["found_by"] == ["meaning"] and passage["similarity"] == 0.5
    assert done.output.summary == f"1 passage [hybrid]: {PAY_STUB} (meaning 0.50)"


async def test_the_search_summary_holds_scores_and_never_text() -> None:
    ctx = await meaning_ctx({"": 0.9})

    done = await execute(
        tools_for("search_passages"), ctx, call("search_passages", query="overtime income")
    )

    assert done.output is not None
    summary = done.output.summary
    assert "[hybrid]: " in summary and "meaning 0.90" in summary and "words " in summary
    assert "overtime" not in summary.lower()


async def test_the_search_summary_names_a_section_and_the_keyword_mode() -> None:
    done = await execute(
        tools_for("search_passages"),
        make_ctx(store=lexical_store()),
        call("search_passages", query="Show me 1024.41(b)", source_set="regulation_x"),
    )

    assert done.output is not None
    assert done.output.summary.startswith(f"{len(done.output.data['passages'])} passage")
    assert "[keyword_only: disabled]: reg-x-1024-41.b (section" in done.output.summary


def test_the_search_tool_keeps_case_details_out_of_queries() -> None:
    # The only guard on what the researcher sends to be embedded (spec FR-012).
    assert "never by the case's figures or names" in SEARCH_PASSAGES.description


async def test_nothing_found_still_says_so_and_names_the_mode() -> None:
    ctx = await meaning_ctx({})

    done = await execute(tools_for("search_passages"), ctx, call("search_passages", query=PAYCHECK))

    assert done.output is not None
    assert done.output.text == "no supporting passage found"
    assert done.output.summary == "no passages [hybrid]"
