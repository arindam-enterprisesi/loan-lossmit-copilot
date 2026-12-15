"""The loss mitigation research plan, checked and merged in code (research R8, FR-020 to FR-024).

Code builds the items the Supervisor plans over, cuts its plan down to what is usable, finds the
items still without a supporting passage and puts the researchers' checked notes together.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.agents.common.research import MAX_ASK_CHARS
from app.agents.loss_mitigation.case import (
    GUIDELINE,
    REGULATION,
    WHATIF,
    build_items,
    default_lm_plan,
    find_lm_gaps,
    lm_working_notes,
    merge_lm_research,
    render_items,
    validate_lm_plan,
)
from app.prompts.schemas.research import LmResearchTask, LmSupervisorDecision
from app.rag.store import get_rag_store
from app.services.lm_pipeline_config import get_pipeline_config

ANGELA = [
    ("repayment_plan", "not_met"),
    ("forbearance", "not_met"),
    ("payment_deferral", "not_met"),
    ("loan_modification", "met"),
    ("short_sale", "not_reached"),
    ("deed_in_lieu", "not_reached"),
]
TOPICS = get_pipeline_config().config.regulation_topics
GUIDE = "sample-investor-a-v1.loan-modification.1"
REGX = "reg-x-1024-41.b"


def items(completeness: str = "incomplete", months: str | None = "3") -> list[Any]:
    delinquent = None if months is None else Decimal(months)
    return build_items(ANGELA, TOPICS, completeness, delinquent)


def ids(found: list[Any]) -> list[str]:
    return [item.id for item in found]


def test_there_is_an_item_per_reached_option_and_per_topic_that_applies() -> None:
    topic_ids = {t.when: f"topic:{t.id}" for t in TOPICS}

    assert ids(items())[:4] == [
        "option:repayment_plan",
        "option:forbearance",
        "option:payment_deferral",
        "option:loan_modification",
    ]
    assert topic_ids["incomplete"] in ids(items())
    assert topic_ids["always"] in ids(items("complete"))
    assert topic_ids["incomplete"] not in ids(items("complete"))
    assert topic_ids["incomplete"] in ids(items("needs_review"))


def test_a_delinquency_topic_applies_only_to_a_delinquent_loan() -> None:
    from app.services.lm_pipeline_config import RegulationTopic

    topic = RegulationTopic(id="late", when="delinquent", question="What happens when late?")
    for months, expected in (("3", True), ("0", False), (None, False)):
        found = build_items([], [topic], "complete", None if months is None else Decimal(months))
        assert (ids(found) == ["topic:late"]) is expected


def test_the_default_tasks_are_one_per_reached_option_and_one_per_topic() -> None:
    plan = default_lm_plan(items())

    assert [(t["agent"], t["findings"]) for t in plan] == [
        (GUIDELINE if i.startswith("option:") else REGULATION, [i]) for i in ids(items())
    ]
    assert all(t["ask"] and t["change"] is None for t in plan)
    assert {t["ask"] for t in plan if t["agent"] == REGULATION} == {t.question for t in TOPICS}


def decide(*tasks: tuple[list[str], str, str, str | None]) -> LmSupervisorDecision:
    return LmSupervisorDecision(
        tasks=[LmResearchTask(items=i, agent=a, ask=ask, change=c) for i, a, ask, c in tasks]
    )


def plan(decision: LmSupervisorDecision, limit: int = 8, only: set[str] | None = None) -> Any:
    return validate_lm_plan(decision, items(), limit=limit, only=only)


def test_a_usable_plan_is_kept_as_the_graph_carries_it() -> None:
    tasks, dropped = plan(
        decide(
            (["option:forbearance"], GUIDELINE, "How is forbearance described?", "budget"),
            (["option:repayment_plan"], WHATIF, "Try a surplus of 900.00", "budget"),
        )
    )

    assert dropped == []
    assert tasks[0] == {
        "findings": ["option:forbearance"],
        "agent": GUIDELINE,
        "ask": "How is forbearance described?",
        "change": None,  # only a what-if names a change
    }
    assert tasks[1]["change"] == "budget"


@pytest.mark.parametrize(
    ("task", "reason"),
    [
        ((["option:refinance"], GUIDELINE, "ask", None), "names no item"),
        ((["option:short_sale"], GUIDELINE, "not reached", None), "names no item"),
        ((["option:forbearance"], REGULATION, "wrong agent", None), "names no item"),
        ((["topic:evaluation_time"], GUIDELINE, "wrong agent", None), "names no item"),
        ((["option:forbearance"], WHATIF, "try something", None), "does not say what to change"),
        ((["option:forbearance"], GUIDELINE, "   ", None), "has no ask"),
        ((["option:forbearance"], GUIDELINE, "x" * (MAX_ASK_CHARS + 1), None), "characters"),
    ],
)
def test_a_task_that_cannot_run_is_dropped_with_the_reason(task: Any, reason: str) -> None:
    tasks, dropped = plan(decide(task))
    assert tasks == []
    assert len(dropped) == 1 and reason in dropped[0]


def test_repeats_and_tasks_over_the_limit_are_dropped() -> None:
    same = (["option:forbearance"], GUIDELINE, "What about forbearance?", None)
    other = (["option:repayment_plan"], GUIDELINE, "What about repayment?", None)

    tasks, dropped = plan(decide(same, same, other), limit=1)

    assert len(tasks) == 1
    assert any("repeats" in d for d in dropped) and any("limit of 1" in d for d in dropped)


def test_a_follow_up_is_limited_to_the_items_with_a_gap() -> None:
    tasks, _ = plan(
        decide(
            (["option:forbearance", "option:repayment_plan"], GUIDELINE, "Again", None),
        ),
        only={"option:forbearance"},
    )
    assert tasks[0]["findings"] == ["option:forbearance"]


def result(
    agent: str, findings: list[str], ask: str = "ask", ok: bool = True, **output: Any
) -> dict[str, Any]:
    base: dict[str, Any] = {"references": [], "facts_to_check": [], "gaps": [], "removed": []}
    if agent == WHATIF:
        base = {"scenarios": [], "removed": []}
    return {
        "task": {"findings": findings, "agent": agent, "ask": ask, "change": None},
        "label": f"{agent}:{','.join(findings)}",
        "ok": ok,
        "error": None if ok else "GatewayError",
        "output": {**base, **output} if ok else None,
    }


def reference(passage: str) -> dict[str, Any]:
    return {"passage_id": passage, "summary": "What it says.", "quote": None}


RESULTS = [
    result(GUIDELINE, ["option:loan_modification"], references=[reference(GUIDE)]),
    result(GUIDELINE, ["option:forbearance"], gaps=["nothing on hardship length"]),
    result(REGULATION, ["topic:evaluation_time"], references=[reference(REGX)]),
    result(REGULATION, ["topic:missing_document"], ok=False),
    result(
        WHATIF,
        ["option:repayment_plan"],
        scenarios=[{"label": "surplus", "explanation": "Hypothetical.", "figures": []}],
    ),
]


def test_a_gap_is_an_item_a_researcher_found_no_passage_for() -> None:
    assert find_lm_gaps(RESULTS) == ["option:forbearance", "topic:missing_document"]


def test_the_research_is_merged_by_passage_with_scenarios_removals_and_failures() -> None:
    merged = merge_lm_research(RESULTS, get_rag_store())

    assert [(r["passage_id"], r["for"]) for r in merged["references"]] == [
        (GUIDE, ["option:loan_modification"]),
        (REGX, ["topic:evaluation_time"]),
    ]
    assert [q["key"] for q in merged["questions"]] == [
        "option:loan_modification",
        "option:forbearance",
        "topic:evaluation_time",
        "topic:missing_document",
    ]
    assert merged["gaps"] == [
        {"findings": ["option:forbearance"], "text": "nothing on hardship length"}
    ]
    assert merged["what_if"][0]["findings"] == ["option:repayment_plan"]
    assert merged["failed"] == ["regulation_researcher:topic:missing_document"]


def test_the_supervisor_reads_the_items_and_what_earlier_rounds_found() -> None:
    text = render_items(items())
    assert "option:forbearance | investor guide researcher or what-if analyst" in text
    assert "Regulation X researcher" in text and "status not_met" in text

    notes = lm_working_notes(RESULTS, find_lm_gaps(RESULTS))
    lines = [f"{n.key}: {n.text}" for n in notes]
    assert any("searched Regulation X" in line and "1 passages" in line for line in lines)
    assert "option:forbearance: no supporting passage found yet" in lines


@pytest.mark.parametrize(
    "ask",
    [
        "Is the borrower eligible for forbearance?",
        "Could the duration be changed to temporary?",
    ],
)
def test_an_ask_with_wording_the_report_may_not_use_is_replaced_by_codes_question(
    ask: str,
) -> None:
    tasks, dropped = plan(decide((["option:forbearance"], GUIDELINE, ask, None)))

    question = next(i.question for i in items() if i.id == "option:forbearance")
    assert [t["ask"] for t in tasks] == [question]
    assert dropped == ["task 1: its ask was replaced by the standard question"]
