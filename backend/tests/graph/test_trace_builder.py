"""The case trail builder and walk: no database, no Neo4j. Rows go in; ids, versions and codes
come out, and nothing a person or a model wrote."""

from __future__ import annotations

import json
from typing import Any

from app.llm.checks import decision_words
from app.services.graph import trace_walk
from app.services.graph.trace_builder import EVIDENCE_LINKS, LABELS, REL_TYPES, build
from tests.graph import trace_rows as r


def labels_ids(trace: Any) -> set[tuple[str, str]]:
    return {(n["label"], n["id"]) for n in trace.nodes}


def has_link(trace: Any, rel: str, a: str, b: str) -> bool:
    return any(x["type"] == rel and x["from_id"] == a and x["to_id"] == b for x in trace.links)


def test_a_loss_mitigation_trail_links_each_result_to_what_it_rests_on() -> None:
    t = build(r.lm_rows())
    assert has_link(t, "READS_LINE", r.CALC, f"{r.DOC}#p1-L31")
    assert has_link(t, "USES", r.CALC, r.CALC2)
    assert has_link(t, "ON_LINE", r.FLAG, f"{r.DOC}#p1-L40")
    assert has_link(t, "RAISED_BY", r.FINDING, r.FLAG)
    assert has_link(t, "EVIDENCED_BY", r.FINDING, r.CALC)
    assert has_link(t, "EVIDENCED_BY", r.FINDING, f"{r.DOC}#p1-L31")
    assert has_link(t, "CITES", f"{r.RUN}|forbearance", "sample-investor-a-v1.forbearance.1")
    assert has_link(t, "CITES", r.TIMING, "reg-x-1024-41.c.1")
    assert has_link(t, "CITES", r.REPORT, "fnma-svc.D2-3.2-01")
    assert has_link(t, "CITES", r.REPORT, "reg-x-1024-41.c.1")
    assert has_link(t, "DRAFTED_BY", r.REPORT, r.AGENT)
    assert has_link(t, "READ", r.AGENT, "fnma-svc.D2-3.2-04")
    assert has_link(t, "READ", r.AGENT, r.CALC)
    assert has_link(t, "OF", r.SIGN, r.REPORT) and has_link(t, "BY", r.SIGN, r.USER)
    assert has_link(t, "ABOUT", "audit-7", r.REPORT)


def test_the_settings_versions_are_nodes_with_their_hash() -> None:
    t = build(r.lm_rows())
    configs = [n for n in t.nodes if n["label"] == "ConfigVersion"]
    assert {(c["props"]["kind"], c["props"]["name"], c["props"]["version"]) for c in configs} == {
        ("rule_set", "sample_investor_a", "v1"),  # in the table and the snapshot: one node
        ("hardship", "hardship", "2026-11-01.1"),  # in the snapshot only
        ("pipeline_settings", "timing_rules", "2026-12-09.1"),
    }
    assert "ILLUSTRATIVE RULES" not in json.dumps(t.nodes)  # a banner is text, not a version
    assert has_link(t, "USED_CONFIG", r.RUN, f"rule_set|sample_investor_a|v1|{'ab' * 6}")
    assert has_link(
        t, "USED_CONFIG", r.TIMING, f"pipeline_settings|timing_rules|2026-12-09.1|{'cd' * 6}"
    )


def test_a_pillar_one_trail_reaches_the_outcome_a_person_recorded() -> None:
    t = build(r.pl_rows())
    assert has_link(t, "FOR", r.OUTCOME, r.REPORT)
    assert has_link(t, "BASED_ON", r.OUTCOME, r.EVAL)
    outcome = next(n for n in t.nodes if n["label"] == "Outcome")
    assert outcome["props"]["outcome"] == "proceed"


def test_no_figure_name_or_free_text_reaches_the_graph() -> None:
    for rows in (r.lm_rows(), r.pl_rows()):
        t = build(rows)
        dump = json.dumps({"n": t.nodes, "l": t.links}, default=str)
        assert r.BORROWER not in dump and "Angela" not in dump
        assert r.AMOUNT not in dump
        for banned in (
            "working",
            "value",
            "formula",
            "message",
            "note",
            "reasons",
            "title",
            "text",
        ):
            assert not any(banned in n["props"] for n in t.nodes), banned
            assert not any(banned in x["props"] for x in t.links), banned


def test_no_property_holds_decision_wording() -> None:
    # the rows hold "approved", "qualifies" and "offered" on purpose; none may be copied
    for t in (build(r.lm_rows()), build(r.pl_rows())):
        words: list[str] = []
        for item in [*t.nodes, *t.links]:
            for key, value in item["props"].items():
                words += decision_words(f"{key} {value}")
        assert words == []


def test_only_declared_labels_and_link_types_appear() -> None:
    t = build(r.pl_rows())
    assert {n["label"] for n in t.nodes} <= set(LABELS)
    assert {x["type"] for x in t.links} <= set(REL_TYPES)
    assert set(EVIDENCE_LINKS) <= set(REL_TYPES)


def test_evidence_that_is_not_a_link_yet_is_counted_not_hidden() -> None:
    t = build(r.lm_rows())
    assert t.skipped["calculation_evidence"] == 1  # the loan record reference
    assert t.skipped["finding_evidence"] == 1  # the checklist item
    assert t.counts()["skipped"] == sum(t.skipped.values())


def test_an_action_that_is_not_a_correction_or_a_sign_off_is_not_a_node() -> None:
    t = build(r.lm_rows())
    assert ("Event", "audit-7") in labels_ids(t) and ("Event", "audit-8") not in labels_ids(t)


def test_the_hash_is_stable_and_changes_with_the_trail() -> None:
    first, again = build(r.lm_rows()), build(r.lm_rows())
    assert first.hash == again.hash and len(first.hash) == 64
    rows = r.lm_rows()
    rows["sign_offs"] = []
    assert build(rows).hash != first.hash


def test_unknown_shapes_are_skipped_never_copied() -> None:
    rows = r.lm_rows()
    rows["findings"][0]["evidence"] = [{"type": "calculation", "id": "not-a-uuid"}, "text", 5]
    rows["calculations"][0]["evidence"] = ["text", {"document_id": "bad", "line_ids": ["x y"]}]
    t = build(rows)
    assert t.skipped["finding_evidence"] >= 3 and t.skipped["calculation_evidence"] >= 2


# --- the walk ----------------------------------------------------------------------------------


def test_why_follows_a_finding_down_to_its_evidence_settings_and_prompt() -> None:
    steps = trace_walk.why(build(r.lm_rows()), r.FINDING)
    found = {(s.label, s.id) for s in steps}
    assert ("Flag", r.FLAG) in found and ("Calculation", r.CALC) in found
    assert ("Line", f"{r.DOC}#p1-L31") in found and ("Document", r.DOC) in found
    assert ("Report", r.REPORT) in found
    # through the report: its run's settings, the passages it cites, the agent and what it read
    assert any(s.label == "ConfigVersion" and s.props["name"] == "sample_investor_a" for s in steps)
    assert ("CitedPassage", "reg-x-1024-41.c.1") in found
    assert any(s.label == "AgentRun" and s.props["prompt_id"] == "lm-writer@5" for s in steps)
    assert ("CitedPassage", "fnma-svc.D2-3.2-04") in found
    assert steps[0].hops == 0 and steps == sorted(steps, key=lambda s: (s.hops, s.label, s.id))


def test_why_a_waterfall_option_reaches_its_passage_and_rule_set() -> None:
    steps = trace_walk.why(build(r.lm_rows()), f"{r.RUN}|forbearance")
    found = {(s.label, s.id) for s in steps}
    assert ("CitedPassage", "sample-investor-a-v1.forbearance.1") in found
    assert any(s.label == "ConfigVersion" and s.props["kind"] == "rule_set" for s in steps)


def test_why_a_timing_item_reaches_the_regulation_and_the_timing_rules_version() -> None:
    steps = trace_walk.why(build(r.lm_rows()), r.TIMING)
    assert [(s.label, s.id) for s in steps if s.label == "CitedPassage"] == [
        ("CitedPassage", "reg-x-1024-41.c.1")
    ]
    assert any(s.label == "ConfigVersion" and s.props["name"] == "timing_rules" for s in steps)


def test_the_walk_stops_at_the_hop_limit_and_knows_an_unknown_id() -> None:
    t = build(r.lm_rows())
    assert max(s.hops for s in trace_walk.why(t, r.FINDING, max_hops=1)) == 1
    assert trace_walk.why(t, "no-such-id") == []


def test_what_people_did_is_found_from_the_reports_reached() -> None:
    t = build(r.pl_rows())
    steps = trace_walk.why(t, r.FINDING)
    rows = trace_walk.sign_offs(t, trace_walk.reached_reports(steps))
    assert {(x["kind"], x["id"]) for x in rows} == {("SignOff", r.SIGN), ("Outcome", r.OUTCOME)}
    signed = next(x for x in rows if x["kind"] == "SignOff")
    assert signed["stage"] == "first" and signed["outcome"] == "reviewed"
