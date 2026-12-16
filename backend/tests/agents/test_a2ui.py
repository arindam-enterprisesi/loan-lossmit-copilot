"""The chat's A2UI cards: built by code from look-up results, checked before they are sent."""

from __future__ import annotations

import copy
from typing import Any

from app.agents import a2ui, chat
from app.llm.checks import decision_words

IDS = {"PL-0001": "11111111-1111-1111-1111-111111111111"}
CASE = {
    "case_ref": "PL-0001",
    "borrower": "Marcus Alleyne",
    "copilot": "Personal loan",
    "status": "With our team",
    "waiting_on_us": True,
    "lane": "Exceptions to review",
    "open_flags": 2,
    "last_activity": "2026-12-08",
}
COUNT = {
    "group_by": "copilot",
    "cases_counted": 4,
    "counts": {"Personal loan": 3, "Mortgage underwriting": 1},
}
LIST = {"total": 3, "shown": 2, "cases": [CASE, {**CASE, "case_ref": "PL-0009", "lane": None}]}
SUMMARY = {
    "found": True,
    "case": CASE,
    "requested": {"amount": "12000.00", "currency": "BBD", "term_months": 48, "purpose": "Car"},
    "affordability_figures": [
        {"name": "Debt service ratio", "value": "34.10%", "working": "a / b"}
    ],
    "rules_not_within_policy": [
        {
            "rule_id": "BB-07",
            "title": "debt service ratio",
            "status": "exception",
            "detail": "Above target.",
            "clause": "BB-07",
        }
    ],
    "recorded_checks": [{"kind": "employer", "result": "clear"}],
    "exceptions": [{"rule_id": "BB-07", "status": "pending", "reason": "Long service"}],
    "revised_terms": [{"amount": "10000.00", "term_months": 36, "status": "sent"}],
    "waiting_on_borrower_for": "A recent payslip",
    "recorded_outcomes": [{"outcome": "refer", "reasons": ["Check income"], "date": "2026-12-08"}],
    "latest_report": {"kind": "credit_memo", "version": 2, "status": "draft"},
    "open_flags": [{"code": "PL-W01", "severity": "warning", "message": "Payslip is old."}],
}
DOCUMENTS = {
    "found": True,
    "case_ref": "PL-0001",
    "documents": [
        {
            "file_name": "payslip.pdf",
            "type": "payslip",
            "status": "needs_review",
            "values": [
                {"name": "net_pay", "value": "2083.61", "certainty": "high", "review": "unreviewed"}
            ],
        },
        {"file_name": "letter.pdf", "type": "job_letter", "status": "reviewed", "values": []},
    ],
}
POLICY_CITATIONS = [
    {"type": "case", "case_ref": "PL-0001", "id": "x"},
    {
        "type": "policy",
        "id": "BB-07",
        "title": "debt service ratio",
        "source": "Barbados addendum, illustrative",
        "lines": ["The debt service ratio is within 35%."],
    },
]


def components(card: dict[str, Any]) -> list[dict[str, Any]]:
    return card["createSurface"]["components"]  # type: ignore[no-any-return]


def kinds(card: dict[str, Any]) -> list[str]:
    return [c["component"] for c in components(card)]


def texts(card: dict[str, Any]) -> list[str]:
    return list(a2ui._strings([components(card), card["createSurface"]["dataModel"]]))


def only(
    tool: str, args: dict[str, Any], result: dict[str, Any], **extra: Any
) -> list[dict[str, Any]]:
    return a2ui.build(
        [(tool, args, result)], ids=IDS, citations=extra.get("citations", []), prefix="abc-123"
    )


# --- the cards -----------------------------------------------------------------------------------


def test_a_count_becomes_stat_tiles_biggest_first() -> None:
    [card] = only("count_cases", {"group_by": "copilot"}, COUNT)
    assert a2ui.validate(card) == []
    stats = [c for c in components(card) if c["component"] == "Stat"]
    assert [(s["label"], s["value"]) for s in stats] == [
        ("Personal loan", "3"),
        ("Mortgage underwriting", "1"),
    ]
    assert card["createSurface"]["metadata"] == {"kind": "count"}
    assert any(t == "Cases by copilot" for t in texts(card))


def test_a_count_says_when_it_is_only_the_cases_waiting_on_us() -> None:
    [card] = only("count_cases", {"group_by": "copilot", "waiting_on_us": True}, COUNT)
    assert any("Cases waiting on us" in t for t in texts(card))


def test_outcome_counts_are_worded_as_labels() -> None:
    result = {"group_by": "outcome", "cases_counted": 2, "counts": {"do_not_proceed": 1}}
    [card] = only("count_cases", {"group_by": "outcome"}, result)
    assert [c["label"] for c in components(card) if c["component"] == "Stat"] == ["Do not proceed"]


def test_nothing_counted_gives_no_card() -> None:
    empty = {"group_by": "lane", "cases_counted": 0, "counts": {}}
    assert only("count_cases", {"group_by": "lane"}, empty) == []


def test_a_list_binds_its_rows_and_links_each_case() -> None:
    [card] = only("list_cases", {}, LIST)
    assert a2ui.validate(card) == []
    surface = card["createSurface"]
    table = next(c for c in surface["components"] if c["component"] == "Table")
    assert table["rows"] == {"@path": "/cases"}
    rows = surface["dataModel"]["cases"]
    assert rows[0]["case"] == {"caseRef": "PL-0001", "caseId": IDS["PL-0001"]}
    assert rows[1]["case"] == {"caseRef": "PL-0009"}  # not a case this person may open
    assert rows[0]["lane"] == {"text": "Exceptions to review", "tone": "watch"}
    assert rows[1]["lane"] is None
    assert rows[0]["action"]["event"] == {
        "name": "ask_followup",
        "userMessage": "Summarise PL-0001.",
        "context": {"caseRef": "PL-0001"},
    }
    assert any("the first 2 shown" in t for t in texts(card))


def test_a_case_card_shows_what_was_looked_up_and_nothing_else() -> None:
    [card] = only("case_summary", {"case_ref": "PL-0001"}, SUMMARY)
    assert a2ui.validate(card) == []
    shown = texts(card)
    for expected in (
        "PL-0001",
        "12,000.00",
        "Marcus Alleyne",
        "34.10%",
        "BB-07",
        "A recent payslip",
    ):
        assert any(expected in t for t in shown), expected
    assert "Waiting on us" in shown
    link = next(c for c in components(card) if c["component"] == "CaseLink")
    assert link["caseId"] == IDS["PL-0001"]
    button = next(c for c in components(card) if c["component"] == "Button")
    assert button["action"]["event"]["userMessage"] == "Show the documents for PL-0001."
    # A person's recorded outcome is shown as theirs, never as a suggestion.
    assert any("Outcome a person recorded" in t for t in shown)


def test_a_case_with_little_on_it_still_makes_a_card() -> None:
    bare = {"found": True, "case": {**CASE, "lane": None, "waiting_on_us": False}}
    [card] = only("case_summary", {"case_ref": "PL-0001"}, bare)
    assert a2ui.validate(card) == []
    assert "Table" not in kinds(card)


def test_documents_list_the_files_and_what_was_read_from_them() -> None:
    [card] = only("case_documents", {"case_ref": "PL-0001"}, DOCUMENTS)
    assert a2ui.validate(card) == []
    model = card["createSurface"]["dataModel"]
    assert [r["file"] for r in model["documents"]] == ["payslip.pdf", "letter.pdf"]
    assert model["documents"][0]["status"] == {"text": "Needs review", "tone": "watch"}
    assert model["documents"][0]["values"] == "1"
    assert model["values_1"][0]["value"] == "2083.61"
    assert "values_2" not in model  # the file with nothing read has no table


def test_the_policy_card_has_the_cited_rules_only() -> None:
    [card] = only("loan_policy", {}, {"rules": []}, citations=POLICY_CITATIONS)
    assert a2ui.validate(card) == []
    shown = texts(card)
    assert "BB-07" in shown and "The debt service ratio is within 35%." in shown
    assert "Barbados addendum, illustrative" in shown
    assert only("loan_policy", {}, {"rules": []}, citations=[POLICY_CITATIONS[0]]) == []


# --- what is kept out ----------------------------------------------------------------------------


def test_decision_wording_from_the_records_never_reaches_a_card() -> None:
    summary = copy.deepcopy(SUMMARY)
    summary["requested"]["purpose"] = "We would offer a car loan"
    summary["rules_not_within_policy"][0]["detail"] = "Applicant is eligible"
    summary["open_flags"][0]["message"] = "Approval was requested"
    [card] = only("case_summary", {"case_ref": "PL-0001"}, summary)
    assert a2ui.validate(card) == []
    assert not [w for t in texts(card) for w in decision_words(t)]
    assert not any("offer a car" in t for t in texts(card))


def test_a_policy_line_with_decision_wording_is_counted_not_shown() -> None:
    cited = [{**POLICY_CITATIONS[1], "lines": ["Fine line.", "Subject to approval."]}]
    [card] = only("loan_policy", {}, {"rules": []}, citations=cited)
    shown = texts(card)
    assert "Fine line." in shown and not any("approval" in t for t in shown)
    assert "1 line(s) are not shown here." in shown


def test_failed_empty_unknown_and_repeated_look_ups_make_no_card() -> None:
    assert only("count_cases", {}, {"error": "the arguments are not valid for this tool"}) == []
    assert only("case_summary", {"case_ref": "PL-9"}, {"found": False, "case_ref": "PL-9"}) == []
    assert only("something_else", {}, COUNT) == []
    twice = a2ui.build(
        [("count_cases", {"group_by": "copilot"}, COUNT)] * 2, ids=IDS, citations=[], prefix="p"
    )
    assert len(twice) == 1


def test_at_most_three_cards_and_each_has_its_own_surface_id() -> None:
    calls = [
        ("count_cases", {"group_by": g}, COUNT) for g in ("copilot", "status", "lane", "outcome")
    ]
    cards = a2ui.build(calls, ids=IDS, citations=[], prefix="m1")
    assert len(cards) == a2ui.MAX_SURFACES
    assert len({c["createSurface"]["surfaceId"] for c in cards}) == 3


def test_a_look_up_that_breaks_the_builder_loses_its_card_not_the_answer() -> None:
    assert only("list_cases", {}, {"cases": [{"borrower": "No reference"}]}) == []


def test_the_copilot_names_match_the_chats() -> None:
    assert a2ui.COPILOTS == chat.COPILOTS


# --- the checks ----------------------------------------------------------------------------------


def make() -> dict[str, Any]:
    return {
        "version": "1.0",
        "createSurface": {
            "surfaceId": "s1",
            "catalogId": a2ui.CATALOG_ID,
            "components": [
                {"id": "root", "component": "Card", "child": "body"},
                {"id": "body", "component": "Column", "children": ["title", "go"]},
                {"id": "title", "component": "Heading", "text": "Hello"},
                {"id": "go_label", "component": "Text", "text": "Go"},
                {
                    "id": "go",
                    "component": "Button",
                    "child": "go_label",
                    "action": {"event": {"name": "ask_followup", "userMessage": "Summarise PL-1."}},
                },
            ],
            "dataModel": {},
        },
    }


def problems_after(change: Any) -> list[str]:
    message = make()
    change(message["createSurface"])
    return a2ui.validate(message)


def test_a_well_formed_card_passes() -> None:
    # "go_label" hangs off the button, so it is reachable from root.
    assert a2ui.validate(make()) == []


def test_the_envelope_must_be_exactly_a_create_surface() -> None:
    message = make()
    message["version"] = "0.9"
    assert "wrong version" in a2ui.validate(message)
    assert a2ui.validate({"version": "1.0", "deleteSurface": {"surfaceId": "s1"}}) == [
        "not a createSurface message"
    ]
    assert "wrong catalog" in problems_after(lambda s: s.update(catalogId="other"))
    assert "unknown createSurface fields" in problems_after(lambda s: s.update(theme={}))


def test_there_is_exactly_one_root_and_ids_are_unique_identifiers() -> None:
    assert "no root component" in problems_after(lambda s: s["components"].pop(0))
    assert "a repeated ID" in problems_after(
        lambda s: s["components"].append(dict(s["components"][2]))
    )
    assert "an ID that is not an identifier" in problems_after(
        lambda s: s["components"][2].update(id="not-valid")
    )


def test_only_catalog_components_with_their_own_properties() -> None:
    assert "a component that is not in the catalog" in problems_after(
        lambda s: s["components"][2].update(component="Script")
    )
    assert "a property Heading does not have" in problems_after(
        lambda s: s["components"][2].update(onClick="x")
    )
    assert "a tone that does not exist" in problems_after(
        lambda s: s["components"][2].update(component="Badge", tone="rainbow")
    )


def test_children_must_exist_form_a_tree_and_be_reachable() -> None:
    assert "a child that does not exist" in problems_after(
        lambda s: s["components"][1].update(children=["title", "ghost"])
    )
    assert "a component used twice or a loop" in problems_after(
        lambda s: s["components"][1].update(children=["title", "title", "go"])
    )
    assert "a component used twice or a loop" in problems_after(
        lambda s: s["components"][1].update(children=["title", "go", "body"])
    )
    assert "a component that cannot be reached from root" in problems_after(
        lambda s: s["components"].append({"id": "lost", "component": "Divider"})
    )


def test_a_button_can_only_ask_a_question() -> None:
    bad = "an action that is not a follow-up question"
    assert bad in problems_after(
        lambda s: s["components"][4].update(action={"event": {"name": "delete_case"}})
    )
    assert bad in problems_after(
        lambda s: s["components"][4].update(
            action={"event": {"name": "ask_followup", "userMessage": "x" * 1001}}
        )
    )
    assert bad in problems_after(lambda s: s["components"][4].update(action={}))


def test_table_rows_must_resolve_and_actions_in_cells_are_checked() -> None:
    columns = [{"key": "a", "label": "A", "kind": "action"}]

    def table(rows: Any) -> Any:
        def change(s: dict[str, Any]) -> None:
            s["components"].append(
                {"id": "t", "component": "Table", "columns": columns, "rows": rows}
            )
            s["components"][1]["children"].append("t")

        return change

    assert problems_after(table([{"a": None}])) == []
    assert "table rows that are not a list of rows" in problems_after(table({"@path": "/missing"}))
    assert "an action that is not a follow-up question" in problems_after(
        table([{"a": {"label": "x", "event": {"name": "other"}}}])
    )
    assert "a table column that is not valid" in problems_after(
        lambda s: (
            s["components"].append(
                {
                    "id": "t",
                    "component": "Table",
                    "columns": [{"key": "a", "label": "A", "kind": "x"}],
                    "rows": [],
                }
            )
            or s["components"][1]["children"].append("t")
        )
    )


def test_decision_wording_anywhere_in_a_card_stops_it() -> None:
    assert "decision wording" in problems_after(
        lambda s: s["components"][2].update(text="Approved")
    )
    assert "decision wording" in problems_after(lambda s: s.update(dataModel={"x": "eligible"}))


# --- charts, a timeline, a flowchart and a form --------------------------------------------------

PIPELINE = {
    "found": True,
    "case_ref": "LM-0001",
    "has_pipeline": True,
    "stages": [
        {"stage": "intake", "name": "Intake", "status": "done", "reason": None},
        {"stage": "documents", "name": "Documents", "status": "waiting", "reason": "A statement"},
        {"stage": "report", "name": "Report", "status": "not_started", "reason": None},
    ],
    "links": [{"from": "intake", "to": "documents"}, {"from": "documents", "to": "report"}],
}
HISTORY = {
    "found": True,
    "case_ref": "PL-0001",
    "changes": [
        {
            "date": "2026-12-08",
            "from": "Submitted",
            "to": "With our team",
            "reason": "Picked up",
            "by": "a team member",
        },
        {
            "date": "2026-12-07",
            "from": "Draft",
            "to": "Submitted",
            "reason": None,
            "by": "the system",
        },
    ],
}


def attach(card: dict[str, Any], component: dict[str, Any], **data: Any) -> dict[str, Any]:
    """The same card with one more component under its body, and some data."""
    card = copy.deepcopy(card)
    surface = card["createSurface"]
    surface["components"].append(component)
    surface["components"][1]["children"].append(component["id"])
    surface["dataModel"].update(data)
    return card


SERIES = [{"label": "A", "value": 3, "tone": "plain"}, {"label": "B", "value": 1}]


def test_a_count_with_several_groups_also_gets_a_bar_chart() -> None:
    [card] = only("count_cases", {"group_by": "copilot"}, COUNT)
    chart = next(c for c in components(card) if c["component"] == "BarChart")
    assert chart["data"] == {"@path": "/counts"}
    assert card["createSurface"]["dataModel"]["counts"][0] == {
        "label": "Personal loan",
        "value": 3,
        "tone": "plain",
    }
    one = {"group_by": "lane", "cases_counted": 1, "counts": {"Outside policy": 1}}
    [single] = only("count_cases", {"group_by": "lane"}, one)
    assert "BarChart" not in kinds(single)  # one bar says nothing


def test_a_list_offers_a_filter_form_and_charts_of_its_own_rows() -> None:
    [card] = only("list_cases", {}, LIST)
    assert a2ui.validate(card) == []
    form = card["createSurface"]["dataModel"]["filter"]
    assert [f["name"] for f in form["fields"]] == ["copilot", "status", "lane"]
    assert "FilterForm" in kinds(card)
    mixed = {
        **LIST,
        "cases": [LIST["cases"][0], {**LIST["cases"][1], "status": "Outcome recorded"}],
    }
    made = {b.name: b for b in a2ui.blocks([("list_cases", {}, mixed)], ids=IDS)}
    assert made["k1_by_status"].shape == "series"
    assert "(of the cases shown)" in made["k1_by_status"].title  # 2 shown of 3 found
    assert [i["value"] for i in made["k1_by_status"].data] == [1, 1]
    assert "k1_by_copilot" not in made  # every case has the same copilot: nothing to compare
    same = {b.name for b in a2ui.blocks([("list_cases", {}, LIST)], ids=IDS)}
    assert "k1_by_status" not in same  # and one status is no chart either


def test_the_filter_offers_the_names_the_chat_knows() -> None:
    assert tuple(chat.LANES.values()) == a2ui.LANES
    assert tuple(dict.fromkeys(chat.STATUSES)) == a2ui.STATUSES


def test_a_pipeline_is_a_flowchart_coloured_by_where_each_stage_stands() -> None:
    [card] = only("case_pipeline", {"case_ref": "LM-0001"}, PIPELINE)
    assert a2ui.validate(card) == []
    assert card["createSurface"]["metadata"] == {"kind": "pipeline"}
    graph = card["createSurface"]["dataModel"]["pipeline"]
    assert [(n["id"], n["tone"], n["note"]) for n in graph["nodes"]] == [
        ("intake", "good", "Done"),
        ("documents", "watch", "Waiting on a person: A statement"),
        ("report", "plain", "Not started"),
    ]
    assert graph["edges"] == PIPELINE["links"]
    assert "1 of 3 stages done" in texts(card)
    no_pipeline = {"found": True, "case_ref": "PL-0001", "has_pipeline": False}
    assert only("case_pipeline", {"case_ref": "PL-0001"}, no_pipeline) == []


def test_a_history_is_a_timeline_newest_first() -> None:
    [card] = only("case_history", {"case_ref": "PL-0001"}, HISTORY)
    assert a2ui.validate(card) == []
    items = card["createSurface"]["dataModel"]["history"]
    assert items[0] == {
        "when": "2026-12-08",
        "title": "With our team",
        "detail": "From Submitted · Picked up · a team member",
        "tone": "plain",
    }
    assert items[1]["detail"] == "From Draft · the system"
    assert only("case_history", {"case_ref": "PL-0001"}, {**HISTORY, "changes": []}) == []


def test_blocks_are_named_for_the_look_up_they_came_from() -> None:
    calls = [
        ("count_cases", {"group_by": "copilot"}, COUNT),
        ("count_cases", {"group_by": "copilot"}, COUNT),  # the same look-up again
        ("case_history", {"case_ref": "PL-0001"}, HISTORY),
        ("case_summary", {"case_ref": "PL-9"}, {"found": False}),
        ("loan_policy", {}, {"rules": []}),
    ]
    found = a2ui.blocks(calls, ids=IDS)
    assert [b.name for b in found] == [
        "k1_counts",
        "k1_scope",
        "k1_counted",
        "k2_ref",
        "k2_history",
        "k2_changes",
    ]
    assert {b.shape for b in found} == {"series", "scalar", "events"}


def test_decision_wording_in_a_timeline_reason_never_reaches_a_card() -> None:
    history = copy.deepcopy(HISTORY)
    history["changes"][0]["reason"] = "Applicant is eligible"
    [card] = only("case_history", {"case_ref": "PL-0001"}, history)
    assert "eligible" not in " ".join(texts(card))


def test_charts_need_labelled_numbers_a_known_direction_and_data_that_exists() -> None:
    bar = {"id": "c", "component": "BarChart", "data": {"@path": "/s"}}
    assert a2ui.validate(attach(make(), bar, s=SERIES)) == []
    assert a2ui.validate(attach(make(), {**bar, "orientation": "vertical"}, s=SERIES)) == []
    assert "a chart direction that does not exist" in a2ui.validate(
        attach(make(), {**bar, "orientation": "sideways"}, s=SERIES)
    )
    sad = "chart data that is not label and number"
    assert sad in a2ui.validate(attach(make(), bar, s=[{"label": "A", "value": "3"}]))
    assert sad in a2ui.validate(attach(make(), bar, s=[{"label": "A", "value": True}]))
    assert sad in a2ui.validate(attach(make(), bar))  # nothing there to draw
    assert sad in a2ui.validate(
        attach(make(), {**bar, "data": [{"label": "A", "value": 1, "tone": "pink"}]})
    )
    donut = {"id": "c", "component": "DonutChart", "data": {"@path": "/s"}, "title": "Shares"}
    assert a2ui.validate(attach(make(), donut, s=SERIES)) == []
    assert "a property DonutChart does not have" in a2ui.validate(
        attach(make(), {**donut, "orientation": "vertical"}, s=SERIES)
    )


def test_tiles_badges_facts_and_timeline_steps_are_checked_for_their_shape() -> None:
    stats = {"id": "c", "component": "Stats", "items": {"@path": "/s"}}
    assert (
        a2ui.validate(attach(make(), stats, s=[{"label": "A", "value": "1,000.00", "hint": "BBD"}]))
        == []
    )
    assert a2ui.validate(attach(make(), stats, s=SERIES)) == []
    assert "tiles that are not label and value" in a2ui.validate(
        attach(make(), stats, s=[{"label": "A"}])
    )
    badges = {"id": "c", "component": "Badges", "items": {"@path": "/s"}}
    assert a2ui.validate(attach(make(), badges, s=[{"text": "Open", "tone": "good"}])) == []
    assert "badges that are not text and tone" in a2ui.validate(
        attach(make(), badges, s=[{"text": "Open", "tone": "pink"}])
    )
    facts = {"id": "c", "component": "Facts", "items": {"@path": "/s"}}
    assert "facts that are not label and value" in a2ui.validate(
        attach(make(), facts, s=[{"label": "A"}])
    )
    line = {"id": "c", "component": "Timeline", "items": {"@path": "/s"}, "caption": "Newest first"}
    assert a2ui.validate(attach(make(), line, s=[{"when": "2026-12-08", "title": "Moved"}])) == []
    assert "timeline steps that are not date and title" in a2ui.validate(
        attach(make(), line, s=[{"when": "2026-12-08"}])
    )


def test_a_flowchart_needs_stages_and_arrows_that_join_them() -> None:
    chart = {"id": "c", "component": "Flowchart", "data": {"@path": "/g"}}
    nodes = [{"id": "a", "label": "A", "tone": "good", "note": "Done"}, {"id": "b", "label": "B"}]
    good = {"nodes": nodes, "edges": [{"from": "a", "to": "b"}]}
    sad = "a flowchart that is not stages and arrows"
    assert a2ui.validate(attach(make(), chart, g=good)) == []
    assert sad in a2ui.validate(
        attach(make(), chart, g={"nodes": nodes, "edges": [{"from": "a", "to": "z"}]})
    )
    assert sad in a2ui.validate(attach(make(), chart, g={"nodes": [*nodes, nodes[0]], "edges": []}))
    assert sad in a2ui.validate(
        attach(make(), chart, g={"nodes": [{"id": "a b", "label": "A"}], "edges": []})
    )
    assert sad in a2ui.validate(attach(make(), chart, g={"nodes": [], "edges": []}))
    assert sad in a2ui.validate(attach(make(), chart, g={"nodes": nodes, "edges": "a->b"}))
    many = [{"id": f"n{i}", "label": "N"} for i in range(a2ui.MAX_NODES + 1)]
    assert sad in a2ui.validate(attach(make(), chart, g={"nodes": many, "edges": []}))


def test_a_filter_form_makes_a_question_of_bounded_size_out_of_choices() -> None:
    form = {"id": "c", "component": "FilterForm", "form": {"@path": "/f"}}
    base = {
        "base": "Show the cases",
        "submit": "Go",
        "fields": [
            {
                "name": "status",
                "label": "Status",
                "phrase": "with the status {}",
                "options": [{"value": "Open", "label": "Open"}],
            }
        ],
    }
    sad = "a filter form that is not valid"
    assert a2ui.validate(attach(make(), form, f=base)) == []
    assert a2ui.validate(attach(make(), form, f=a2ui_filter())) == []
    for change in (
        {"fields": []},
        {"base": 3},
        {
            "fields": [{**base["fields"][0], "phrase": "with the status"}]
        },  # nowhere to put the choice
        {"fields": [{**base["fields"][0], "options": []}]},
        {"fields": [{**base["fields"][0], "name": "no spaces"}]},
        {"fields": [base["fields"][0], base["fields"][0]]},  # two fields with one name
        {"fields": [{**base["fields"][0], "options": [{"value": "x", "label": "y" * 1000}]}]},
    ):
        assert sad in a2ui.validate(attach(make(), form, f={**base, **change})), change


def a2ui_filter() -> dict[str, Any]:
    return a2ui._filter_form()
