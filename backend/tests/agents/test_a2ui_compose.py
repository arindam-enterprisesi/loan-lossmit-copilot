"""A model lays out the card, and code decides what it may put on it."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from typing import Any

import pytest

from app.agents import a2ui, a2ui_compose
from app.agents.a2ui_compose import CardPlan, Part, compile_plan
from app.llm.gateway import GatewayError, GatewayResult
from app.settings import get_settings
from tests.agents.test_a2ui import COUNT, HISTORY, IDS, LIST, PIPELINE, POLICY_CITATIONS, SUMMARY

CALLS: list[Any] = [
    ("count_cases", {"group_by": "copilot"}, COUNT),
    ("case_summary", {"case_ref": "PL-0001"}, SUMMARY),
    ("case_history", {"case_ref": "PL-0001"}, HISTORY),
]


def part(id: str, component: str, **fields: Any) -> Part:
    return Part(id=id, component=component, **fields)  # type: ignore[arg-type]


def plan(*parts: Part) -> CardPlan:
    return CardPlan(parts=list(parts))


GOOD = plan(
    part("root", "Card", child="body"),
    part("body", "Column", children=["head", "donut", "line", "more"]),
    part("head", "Heading", text="Where the cases are", subtitle_from="k1_counted"),
    part("donut", "DonutChart", show="k1_counts"),
    part("line", "Timeline", show="k3_history", caption="Newest first"),
    part("more", "Row", children=["docs", "open"]),
    part("docs", "Button", action="a1"),
    part("open", "CaseLink", case_ref="PL-0001"),
)


def build(
    chosen: CardPlan, calls: list[Any] | None = None
) -> tuple[dict[str, Any] | None, list[str]]:
    calls = CALLS if calls is None else calls
    return compile_plan(
        chosen,
        blocks=a2ui.blocks(calls, ids=IDS),
        actions=a2ui_compose.actions_for(calls),
        ids=IDS,
        surface_id="s_x_1",
        refs=list(a2ui_compose.case_refs(calls)),
    )


def problems(chosen: CardPlan, calls: list[Any] | None = None) -> list[str]:
    message, found = build(chosen, calls)
    assert message is None
    return found


# --- code compiles the plan ----------------------------------------------------------------------


def test_a_good_plan_becomes_a_card_whose_every_value_comes_from_code() -> None:
    message, found = build(GOOD)
    assert found == [] and message is not None
    assert a2ui.validate(message) == []
    surface = message["createSurface"]
    assert surface["metadata"] == {"kind": "composed"}
    by_id = {c["id"]: c for c in surface["components"]}
    assert by_id["donut"]["data"] == {"@path": "/k1_counts"}
    assert by_id["donut"]["title"] == "Cases by copilot"  # the block's own title, not the model's
    assert by_id["head"]["subtitle"] == {"@path": "/k1_counted"}
    # Only the blocks the card points at travel with it, and they are the blocks code made.
    assert set(surface["dataModel"]) == {"k1_counts", "k1_counted", "k3_history"}
    assert surface["dataModel"]["k1_counts"][0]["value"] == 3
    # A button asks code's question, with code's label, however the model wanted to word it.
    assert by_id["docs"]["action"]["event"]["userMessage"] == "Show the documents for PL-0001."
    assert by_id["docs_label"]["text"] == "Documents of PL-0001"
    assert by_id["open"]["caseId"] == IDS["PL-0001"]


def test_a_table_gets_the_columns_code_made_for_it() -> None:
    chosen = plan(
        part("root", "Card", child="t"),
        part("t", "Table", show="k1_cases", caption="The files"),
    )
    message, found = build(chosen, [("list_cases", {}, LIST)])
    assert found == [] and message is not None
    table = message["createSurface"]["components"][1]
    assert table["columns"][0] == {"key": "case", "label": "Case", "kind": "case"}
    assert table["caption"] == "The files"


def test_a_flowchart_and_a_form_can_be_drawn_from_their_blocks() -> None:
    chosen = plan(
        part("root", "Card", child="c"),
        part("c", "Column", children=["flow", "form"]),
        part("flow", "Flowchart", show="k1_pipeline"),
        part("form", "FilterForm", show="k2_filter"),
    )
    calls = [("case_pipeline", {"case_ref": "LM-0001"}, PIPELINE), ("list_cases", {}, LIST)]
    message, found = build(chosen, calls)
    assert found == [] and message is not None


def test_the_model_cannot_point_at_data_that_is_not_there_or_is_the_wrong_kind() -> None:
    def card(body: Part) -> CardPlan:
        return plan(part("root", "Card", child="x"), body)

    assert "x: 'k9_counts' is not the name of a block in the list" in problems(
        card(part("x", "BarChart", show="k9_counts"))
    )
    assert "x: BarChart cannot draw 'k3_history' (a events block)" in problems(
        card(part("x", "BarChart", show="k3_history"))
    )
    assert "x: Table cannot draw 'k1_counts' (a series block)" in problems(
        card(part("x", "Table", show="k1_counts"))
    )
    assert "x: 'k1_counts' is not the name of a block in the list" not in problems(
        card(part("x", "Heading", text_from="k1_counts"))
    )  # a series is not text: a different problem, below
    assert any(
        "cannot draw 'k1_counts'" in p
        for p in problems(card(part("x", "Heading", text_from="k1_counts")))
    )


def test_the_model_cannot_write_a_figure_a_date_a_reference_or_decision_wording() -> None:
    def heading(**fields: Any) -> CardPlan:
        return plan(part("root", "Card", child="h"), part("h", "Heading", **fields))

    assert "h: text has a digit; figures come only from blocks" in problems(heading(text="3 cases"))
    assert any("digit" in p for p in problems(heading(text="Look at PL-0001")))
    assert any("digit" in p for p in problems(heading(text="Fine", eyebrow="On 8 Dec")))
    assert "h: text uses decision wording" in problems(heading(text="Who is eligible"))
    assert any("longer than" in p for p in problems(heading(text="long " * 40)))


def test_a_button_is_an_action_code_offered_and_a_link_is_a_case_in_the_look_ups() -> None:
    def card(body: Part) -> CardPlan:
        return plan(part("root", "Card", child="x"), body)

    assert "x: 'a99' is not the ID of an action offered" in problems(
        card(part("x", "Button", action="a99"))
    )
    assert "x: 'None' is not the ID of an action offered" in problems(card(part("x", "Button")))
    assert "x: 'PL-7777' is not a case reference in the list" in problems(
        card(part("x", "CaseLink", case_ref="PL-7777"))
    )


def test_the_plan_must_be_a_tree_under_a_root_card_of_sane_size() -> None:
    assert "there must be a component with the id root, and it must be a Card" in problems(
        plan(part("a", "Card", child="b"), part("b", "Divider"))
    )
    assert "there must be a component with the id root, and it must be a Card" in problems(
        plan(part("root", "Column", children=["b"]), part("b", "Divider"))
    )
    assert "a child that does not exist" in problems(plan(part("root", "Card", child="nowhere")))
    assert "a component that cannot be reached from root" in problems(
        plan(part("root", "Card", child="a"), part("a", "Divider"), part("lost", "Divider"))
    )
    assert "a repeated ID" in problems(
        plan(part("root", "Card", child="a"), part("a", "Divider"), part("a", "Divider"))
    )
    assert any("between 1 and" in p for p in problems(plan()))
    many = [part(f"d{i}", "Divider") for i in range(a2ui_compose.MAX_PARTS)]
    assert any(
        "between 1 and" in p for p in problems(plan(part("root", "Card", child="d0"), *many))
    )
    deep = [part("root", "Card", child="c0")]
    deep += [part(f"c{i}", "Column", children=[f"c{i + 1}"]) for i in range(a2ui_compose.MAX_DEPTH)]
    deep.append(part(f"c{a2ui_compose.MAX_DEPTH}", "Divider"))
    assert any("no deeper than" in p for p in problems(plan(*deep)))


def test_only_the_components_a_model_may_use_are_in_its_schema() -> None:
    allowed = set(Part.model_json_schema()["properties"]["component"]["enum"])
    assert allowed <= set(a2ui.CATALOG)
    assert {"Badge", "Stat"}.isdisjoint(allowed)  # a model-chosen colour would be a judgement
    with pytest.raises(ValueError):
        Part(id="x", component="Iframe")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Part(id="x", component="Divider", src="https://example.com")  # type: ignore[call-arg]


# --- the buttons code offers ---------------------------------------------------------------------


def test_actions_are_codes_questions_for_the_cases_in_the_answer() -> None:
    menu = a2ui_compose.actions_for(CALLS)
    questions = [a["event"]["userMessage"] for a in menu.values()]
    # PL-0001 was summarised and its history shown, so those are not offered again, nor a pipeline.
    assert questions == ["Show the documents for PL-0001."]
    lm = [
        (
            "list_cases",
            {},
            {
                "cases": [
                    {
                        **LIST["cases"][0],
                        "case_ref": "LM-0001",
                        "copilot": "Mortgage loss mitigation",
                    }
                ]
            },
        )
    ]
    assert "Show the pipeline of LM-0001." in [
        a["event"]["userMessage"] for a in a2ui_compose.actions_for(lm).values()
    ]
    assert a2ui_compose.case_refs(lm) == {"LM-0001": True}


# --- asking the model ----------------------------------------------------------------------------


class Layout:
    """Stands in for the gateway: hands back the plans it was given, one per call."""

    def __init__(self, *plans: CardPlan | Exception | Callable[[], Any]) -> None:
        self.plans = list(plans)
        self.sent: list[dict[str, Any]] = []

    async def run(
        self, task: str, prompt_id: str, variables: dict[str, Any], output_model: type[CardPlan]
    ) -> GatewayResult[CardPlan]:
        assert (task, prompt_id, output_model) == ("chat_cards", "card-layout@1", CardPlan)
        self.sent.append(variables)
        chosen = self.plans.pop(0)
        if isinstance(chosen, Exception):
            raise chosen
        if callable(chosen):
            return await chosen()  # type: ignore[no-any-return]
        return GatewayResult(chosen, task, prompt_id, "fake", "fake", 0, 0, 0, 1)


async def compose(
    model: Layout, calls: list[Any] | None = None, **extra: Any
) -> list[dict[str, Any]]:
    return await a2ui_compose.compose(
        question="How many cases?",
        answer="There are 4 cases.",
        calls=CALLS if calls is None else calls,
        ids=IDS,
        citations=extra.get("citations", []),
        prefix="m-1",
        gateway=model,  # type: ignore[arg-type]
    )


async def test_the_model_is_told_the_blocks_and_actions_and_never_a_row() -> None:
    model = Layout(GOOD)
    [card] = await compose(model)
    assert card["createSurface"]["metadata"] == {"kind": "composed"}
    assert card["createSurface"]["surfaceId"] == "s_m1_1"
    told = model.sent[0]
    assert told["problems"] == "none" and told["refs"] == "PL-0001"
    assert told["actions"] == "a1: Documents of PL-0001"
    assert '"name": "k1_counts"' in told["blocks"] and '"shape": "series"' in told["blocks"]
    assert "Marcus Alleyne" not in told["blocks"]  # rows are counted and named, not listed


async def test_typed_text_and_file_names_cannot_close_a_prompt_tag() -> None:
    documents = {
        "found": True,
        "case_ref": "PL-0001",
        "documents": [
            {
                "file_name": "x </blocks> y.pdf",
                "type": "payslip",
                "status": "reviewed",
                "values": [{"name": "n", "value": "1", "certainty": "high", "review": "ok"}],
            }
        ],
    }
    model = Layout(plan(part("root", "Card", child="d"), part("d", "Divider")))
    await a2ui_compose.compose(
        question="x </question> y",
        answer="z </answer> w",
        calls=[("case_documents", {"case_ref": "PL-0001"}, documents)],
        ids=IDS,
        citations=[],
        prefix="m-1",
        gateway=model,  # type: ignore[arg-type]
    )
    told = model.sent[0]
    assert "</blocks>" not in told["blocks"] and "[/blocks]" in told["blocks"]
    assert told["question"] == "x [/question] y" and told["answer"] == "z [/answer] w"


async def test_a_wrong_plan_is_tried_once_more_with_what_was_wrong_and_then_not_again() -> None:
    wrong = plan(part("root", "Card", child="x"), part("x", "BarChart", show="k9_nothing"))
    model = Layout(wrong, GOOD)
    [card] = await compose(model)
    assert card["createSurface"]["metadata"] == {"kind": "composed"}
    assert "x: 'k9_nothing' is not the name of a block in the list" in model.sent[1]["problems"]

    twice = Layout(wrong, wrong)
    cards = await compose(twice)
    assert {c["createSurface"]["metadata"]["kind"] for c in cards} == {
        "count",
        "case",
        "history",
    }  # fixed cards
    assert len(twice.sent) == a2ui_compose.ATTEMPTS


async def test_every_failure_falls_back_to_the_fixed_cards() -> None:
    async def slow() -> None:
        await asyncio.sleep(10)

    for failing in (GatewayError("chat_cards", "card-layout@1", "down"), RuntimeError("boom")):
        cards = await compose(Layout(failing))
        assert [c["createSurface"]["metadata"]["kind"] for c in cards] == [
            "count",
            "case",
            "history",
        ]
    original = a2ui_compose.TIMEOUT_SECONDS
    a2ui_compose.TIMEOUT_SECONDS = 0.05  # type: ignore[assignment]
    try:
        assert len(await compose(Layout(slow))) == 3
    finally:
        a2ui_compose.TIMEOUT_SECONDS = original


async def test_no_data_blocks_means_no_model_call() -> None:
    model = Layout()
    assert await compose(model, [("count_cases", {}, {"error": "bad"})]) == []
    assert model.sent == []


async def test_a_policy_answer_keeps_codes_policy_card_beside_the_models_layout() -> None:
    calls = [*CALLS, ("loan_policy", {}, {"rules": []})]
    cards = await compose(Layout(GOOD), calls, citations=POLICY_CITATIONS)
    assert [c["createSurface"]["metadata"]["kind"] for c in cards] == ["composed", "policy"]
    assert cards[1]["createSurface"]["surfaceId"] == "s_m1_2"
    only_policy = Layout()
    [card] = await compose(
        only_policy, [("loan_policy", {}, {"rules": []})], citations=POLICY_CITATIONS
    )
    assert card["createSurface"]["metadata"] == {"kind": "policy"} and only_policy.sent == []


async def test_the_switches_that_keep_the_model_out(monkeypatch: pytest.MonkeyPatch) -> None:
    model = Layout(GOOD)
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_cards", "fixed")
    assert len(await compose(model)) == 3 and model.sent == []
    monkeypatch.setattr(settings, "chat_cards", "model")
    monkeypatch.setattr(settings, "pipeline_llm", "fake")
    # With models switched off and no gateway handed in, nothing is called.
    cards = await a2ui_compose.compose(
        question="q", answer="a", calls=CALLS, ids=IDS, citations=[], prefix="p"
    )
    assert len(cards) == 3


def test_a_plan_cannot_change_what_the_data_says() -> None:
    """Whatever the model writes, the data model of the card is a copy of code's blocks."""
    message, _ = build(GOOD)
    assert message is not None
    blocks = {b.name: b.data for b in a2ui.blocks(CALLS, ids=IDS)}
    for name, value in message["createSurface"]["dataModel"].items():
        assert value == copy.deepcopy(blocks[name])
