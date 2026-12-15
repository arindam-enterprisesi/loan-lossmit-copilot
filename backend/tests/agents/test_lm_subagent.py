"""What the Supervisor's sub-agent tools check in code before a sub-agent runs (research R8).

A model proposes a task; code disposes. Each tool takes only items code listed that its agent
covers, an ask of usable length, no repeat of an earlier task and no more tasks than the run's
limit. The same bounds as ``validate_lm_plan``, which is tested in ``test_lm_research.py``.
"""

from __future__ import annotations

import pytest

from app.agents.common.research import GUIDELINE, WHATIF
from app.agents.loss_mitigation.case import REGULATION, LmCase, build_items
from app.agents.loss_mitigation.state import LmToolContext
from app.agents.loss_mitigation.subagent import check_task, label_of
from app.agents.tools.output import ToolError
from app.services.lm_pipeline_config import get_pipeline_config
from tests.agents.fakes import make_context

STATUSES = [
    ("repayment_plan", "not_met"),
    ("loan_modification", "met"),
    ("short_sale", "not_reached"),
]
TOPICS = get_pipeline_config().config.regulation_topics


def context(limit: int = 10) -> LmToolContext:
    base = make_context()
    items = build_items(STATUSES, TOPICS, "incomplete", None)
    return LmToolContext(
        session=base.session,
        case_id=base.case_id,
        config=base.config,
        store=base.store,
        case=LmCase(tuple(items), "incomplete"),
        task_limit=limit,
    )


def test_a_task_over_known_items_its_agent_covers_is_accepted() -> None:
    task = check_task(context(), GUIDELINE, ["option:repayment_plan"], "What does it need?", None)

    assert task["findings"] == ["option:repayment_plan"]
    assert label_of(task) == "guideline_researcher:option:repayment_plan"


@pytest.mark.parametrize(
    ("agent", "items", "change"),
    [
        (GUIDELINE, ["option:made_up"], None),  # code did not list it
        (GUIDELINE, ["option:short_sale"], None),  # not reached: not an item
        (GUIDELINE, [f"topic:{TOPICS[0].id}"], None),  # the other agent's kind
        (REGULATION, ["option:repayment_plan"], None),
        (WHATIF, ["option:repayment_plan"], None),  # a what-if must say what to change
    ],
)
def test_a_task_that_names_no_item_its_agent_covers_is_refused(
    agent: str, items: list[str], change: str | None
) -> None:
    ctx = context()

    with pytest.raises(ToolError):
        check_task(ctx, agent, items, "What now?", change)  # type: ignore[arg-type]

    assert ctx.claimed == set()  # a refused task takes no place


def test_the_same_task_is_not_run_twice() -> None:
    ctx = context()
    check_task(ctx, GUIDELINE, ["option:repayment_plan"], "What does it need?", None)

    with pytest.raises(ToolError, match="repeats"):
        check_task(ctx, GUIDELINE, ["option:repayment_plan"], "what does it need?", None)


def test_no_more_tasks_than_the_limit() -> None:
    ctx = context(limit=1)
    check_task(ctx, GUIDELINE, ["option:repayment_plan"], "What does it need?", None)

    with pytest.raises(ToolError, match="limit"):
        check_task(ctx, GUIDELINE, ["option:loan_modification"], "And this one?", None)


def test_an_ask_with_decision_wording_is_replaced_by_the_standard_question() -> None:
    task = check_task(
        context(), GUIDELINE, ["option:repayment_plan"], "Is the borrower eligible for it?", None
    )

    assert "eligible" not in task["ask"].lower()
    assert task["ask"] == "What does the investor guide say about the repayment plan option?"


def test_an_ask_over_the_length_limit_is_refused() -> None:
    with pytest.raises(ToolError, match="characters"):
        check_task(context(), GUIDELINE, ["option:repayment_plan"], "x" * 400, None)
