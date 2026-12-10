"""The case trail in a real Neo4j: runs only when NEO4J_URI is set and reachable (CI starts a
Neo4j service). Each test loads a synthetic trail and removes it again."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.services.graph import rulebook_loader, trace_loader, trace_walk
from app.services.graph import trace_queries as q
from app.services.graph.neo4j_links import SessionRunner
from app.services.graph.rebuild import current_rulebook
from app.services.graph.trace import why_from_neo4j
from app.services.graph.trace_builder import SHARED, Trace, build
from tests.graph import trace_rows as r

pytestmark = pytest.mark.skipif(not os.environ.get("NEO4J_URI"), reason="NEO4J_URI is not set")

# not a real case: the demo database may hold the real ones
TEST_REF = "LM-TEST"


async def _driver() -> Any:
    """A driver made for this test: the cached one belongs to the first test's event loop."""
    from app.services.graph import driver as drv

    drv.get_driver.cache_clear()
    try:
        await drv.get_driver().verify_connectivity()
    except Exception as exc:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Neo4j is not reachable at NEO4J_URI: {type(exc).__name__}")
    return drv.get_driver()


async def _remove(driver: Any, trace: Trace) -> None:
    async with driver.session() as session:
        await session.run("MATCH (n:Trace {case_id: $c}) DETACH DELETE n", c=trace.case_id)
        await session.run("MATCH (m:TraceMeta {case_id: $c}) DELETE m", c=trace.case_id)
        shared = [n["id"] for n in trace.nodes if n["label"] in SHARED]
        # shared nodes go only if no other case still points at them
        await session.run("MATCH (n:Trace) WHERE n.id IN $ids AND NOT (n)--() DELETE n", ids=shared)


def _trace(*, cites: str | None = None) -> Trace:
    rows = r.lm_rows()
    rows["case"]["ref"] = TEST_REF
    if cites:
        rows["reports"][0]["sections"]["guideline_references"][0]["passage_id"] = cites
    return build(rows)


@pytest.fixture
async def loaded() -> AsyncIterator[tuple[Any, Trace]]:
    driver = await _driver()
    trace = _trace()
    await _remove(driver, trace)
    await rulebook_loader.load(driver, current_rulebook())
    await trace_loader.load(driver, trace, force=True)
    try:
        yield driver, trace
    finally:
        await _remove(driver, trace)
        await driver.close()


async def test_why_from_neo4j_matches_why_from_memory(loaded: tuple[Any, Trace]) -> None:
    driver, trace = loaded
    runner = SessionRunner(driver)
    for start in (r.FINDING, f"{r.RUN}|forbearance", r.TIMING, r.CALC, r.REPORT):
        memory = trace_walk.why(trace, start)
        graph = await why_from_neo4j(runner, start)
        assert [(s.label, s.id, s.hops) for s in graph] == [(s.label, s.id, s.hops) for s in memory]
    assert await why_from_neo4j(runner, "no-such-id") == []


async def test_sign_offs_come_back_from_neo4j(loaded: tuple[Any, Trace]) -> None:
    driver, _ = loaded
    [row] = await SessionRunner(driver).run(q.SIGN_OFFS, ids=[r.REPORT])
    [sign] = [s for s in row["sign_offs"] if s.get("id")]
    assert sign["stage"] == "first" and sign["outcome"] == "reviewed"


async def test_loading_twice_is_a_no_op_and_a_changed_case_replaces_itself(
    loaded: tuple[Any, Trace],
) -> None:
    driver, trace = loaded
    assert await trace_loader.load(driver, trace) is False
    rows = r.lm_rows()
    rows["case"]["ref"] = TEST_REF
    rows["sign_offs"] = []
    changed = build(rows)
    assert await trace_loader.load(driver, changed) is True
    [row] = await SessionRunner(driver).run(q.SIGN_OFFS, ids=[r.REPORT])
    assert [s for s in row["sign_offs"] if s.get("id")] == []


async def test_a_rulebook_reload_keeps_the_trail(loaded: tuple[Any, Trace]) -> None:
    driver, trace = loaded
    await rulebook_loader.load(driver, current_rulebook(), force=True)
    assert await trace_loader.load(driver, trace) is False  # its stamp survived
    steps = await why_from_neo4j(SessionRunner(driver), r.FINDING)
    assert any(s.label == "CitedPassage" for s in steps)


async def test_impact_lists_the_case_and_whether_its_report_was_signed_off(
    loaded: tuple[Any, Trace],
) -> None:
    driver, _ = loaded
    runner = SessionRunner(driver)
    rows = await runner.run(q.IMPACT_PASSAGE, id="reg-x-1024-41.c.1")
    mine = [x for x in rows if x["case_ref"] == TEST_REF]
    assert {x["via"] for x in mine} >= {"TimingItem", "Report"}
    assert any(x["via"] == "Report" and x["sign_offs"] == 1 for x in mine)
    by_prompt = await runner.run(q.IMPACT_PROMPT, prompt="lm-writer@5")
    assert any(x["case_ref"] == TEST_REF and x["report_id"] == r.REPORT for x in by_prompt)
    by_rule_set = await runner.run(
        q.IMPACT_CONFIG, kind="rule_set", name="sample_investor_a", version="v1"
    )
    assert any(x["case_ref"] == TEST_REF and x["sign_offs"] == 1 for x in by_rule_set)


async def test_a_citation_to_a_passage_the_rulebook_no_longer_has_is_found() -> None:
    driver = await _driver()
    trace = _trace(cites="reg-x-1024-41.c")  # the old paragraph id, now .c.1
    await _remove(driver, trace)
    await rulebook_loader.load(driver, current_rulebook())
    await trace_loader.load(driver, trace, force=True)
    try:
        rows = await SessionRunner(driver).run(q.DANGLING)
        # other cases in a developer's database may cite it too, so check ours is among them
        mine = {x["passage_id"] for x in rows if TEST_REF in x["cases"]}
        assert mine == {"reg-x-1024-41.c"}
    finally:
        await _remove(driver, trace)
        await driver.close()
