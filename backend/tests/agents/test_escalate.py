"""A sub-agent under model routing: when it is redone, and what is reported and recorded."""

from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.common.escalate import redo_reason, run_routed
from app.db.enums import AgentRunName, AgentRunStatus

GOOD = {"references": [{"passage_id": "P1"}], "removed": [], "exhausted": False}
EMPTY = {"references": [], "removed": [], "exhausted": False}


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The run log rows ``logged`` would write."""
    written: list[dict[str, Any]] = []

    async def record(session: Any, run: Any, agent: Any, **row: Any) -> None:
        written.append(row)

    monkeypatch.setattr("app.agents.common.logged.record_agent_run", record)
    return written


async def routed(
    results: list[Any], *, routing: bool = True, agent: str = "guideline_researcher"
) -> tuple[Any, dict[str, str], list[Any]]:
    tiers: list[Any] = []
    failed: dict[str, str] = {}

    async def work(tier: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return dict(result), {}

    def context(tier: Any) -> Any:
        tiers.append(tier)
        return tier

    output = await run_routed(
        SimpleNamespace(),  # type: ignore[arg-type]
        SimpleNamespace(id=1),  # type: ignore[arg-type]
        AgentRunName(agent),
        routing=routing,
        context=context,
        work=work,
        failed=failed,
        label="task",
    )
    return output, failed, tiers


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        (GOOD, None),
        (EMPTY, "nothing_found"),
        ({"scenarios": [], "removed": []}, "nothing_found"),
        ({**GOOD, "removed": [{"where": "x"}]}, "removed_by_checks"),
        ({**GOOD, "exhausted": True}, "budget_spent"),
    ],
)
def test_what_asks_for_a_redo(output: dict[str, Any], reason: str | None) -> None:
    assert redo_reason(output) == reason


async def test_routing_off_is_one_run_on_the_task_model(rows: list[dict[str, Any]]) -> None:
    output, failed, tiers = await routed([EMPTY], routing=False)
    assert (output, failed, tiers) == (EMPTY, {}, [None])
    assert len(rows) == 1


async def test_a_task_that_is_not_listed_is_not_routed(rows: list[dict[str, Any]]) -> None:
    _, _, tiers = await routed([EMPTY], agent="writer")
    assert tiers == [None]


async def test_a_good_light_result_is_kept(rows: list[dict[str, Any]]) -> None:
    output, _, tiers = await routed([GOOD])
    assert tiers == ["light"]
    assert output["tier"] == "light" and "redo_reason" not in output


async def test_a_failed_check_is_redone_once_on_standard(rows: list[dict[str, Any]]) -> None:
    output, failed, tiers = await routed([EMPTY, EMPTY])
    assert tiers == ["light", "standard"]
    assert output["tier"] == "standard" and output["redo_of"] == "nothing_found"
    assert failed == {}
    assert rows[0]["output"]["redo_reason"] == "nothing_found"
    assert len(rows) == 2


async def test_an_error_that_the_redo_fixes_is_not_reported(rows: list[dict[str, Any]]) -> None:
    output, failed, _ = await routed([RuntimeError(), GOOD])
    assert output["redo_of"] == "error"
    assert failed == {}
    assert [r["status"] for r in rows] == [AgentRunStatus.FAILED, AgentRunStatus.SUCCEEDED]


async def test_two_errors_are_reported_once(rows: list[dict[str, Any]]) -> None:
    output, failed, _ = await routed([RuntimeError(), ValueError()])
    assert output is None
    assert failed == {"task": "ValueError"}


async def test_the_first_result_survives_a_failed_redo(rows: list[dict[str, Any]]) -> None:
    output, failed, _ = await routed([EMPTY, RuntimeError()])
    assert output["tier"] == "light"
    assert failed == {}
