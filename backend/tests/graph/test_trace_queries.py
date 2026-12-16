"""The case trail's fixed Cypher, its loader and its commands, against stand-ins: no server."""

from __future__ import annotations

from typing import Any

import pytest

from app.services.graph import rulebook_loader, trace_loader, trace_walk
from app.services.graph import trace_queries as q
from app.services.graph.trace import why_from_neo4j
from app.services.graph.trace_builder import EVIDENCE_LINKS, build
from tests.graph import trace_rows as r

READ_ONLY = (
    q.WHY,
    q.SIGN_OFFS,
    q.IMPACT_PASSAGE,
    q.IMPACT_CONFIG,
    q.IMPACT_PROMPT,
    q.IMPACT_POLICY_PACK,
    q.DANGLING,
    q.META,
)


def test_every_trail_query_is_read_only() -> None:
    for text in READ_ONLY:
        for verb in ("DELETE", "CREATE", "SET ", "MERGE", "REMOVE", "DROP", "CALL "):
            assert verb not in text, (verb, text[:40])


def test_the_hop_count_is_checked_before_it_goes_into_the_query() -> None:
    assert "*0..3]" in q.why(3)
    for bad in (0, 9, "1; MATCH (n) DETACH DELETE n"):
        with pytest.raises(ValueError):
            q.why(bad)  # type: ignore[arg-type]
    assert all(rel in q.why(2) for rel in EVIDENCE_LINKS)


class Canned:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.seen: list[tuple[str, dict[str, Any]]] = []

    async def run(self, query: str, **parameters: Any) -> list[dict[str, Any]]:
        self.seen.append((query, parameters))
        return self.rows


async def test_rows_from_neo4j_become_the_same_steps_as_the_memory_walk() -> None:
    steps = trace_walk.why(build(r.lm_rows()), r.FINDING)
    rows = [{"label": s.label, "id": s.id, "hops": s.hops, "props": s.props} for s in steps]
    runner = Canned(rows)
    assert await why_from_neo4j(runner, r.FINDING) == steps
    assert runner.seen[0][1] == {"id": r.FINDING}


class Recording:
    """A Neo4j driver that records the statements it is given."""

    def __init__(self, stored: str | None = None) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.stored = stored

    def session(self, **_: Any) -> Recording:
        return self

    async def __aenter__(self) -> Recording:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def run(self, statement: str, **parameters: Any) -> Recording:
        self.statements.append((statement, parameters))
        return self

    async def single(self) -> dict[str, str] | None:
        return None if self.stored is None else {"hash": self.stored}


async def test_the_loader_replaces_only_this_cases_nodes_and_stamps_the_hash_last() -> None:
    trace = build(r.lm_rows())
    driver = Recording()
    assert await trace_loader.load(driver, trace) is True
    texts = [s for s, _ in driver.statements]
    deletes = [t for t in texts if "DELETE" in t]
    assert deletes == ["MATCH (n:Trace {case_id: $case_id}) DETACH DELETE n"]
    assert "TraceMeta" in texts[-1] and driver.statements[-1][1]["hash"] == trace.hash
    # shared nodes (settings versions, cited passages, people) are merged before any link
    first_link = next(i for i, t in enumerate(texts) if "MATCH (a:" in t)
    merged = [t for t in texts[:first_link] if t.startswith("UNWIND")]
    assert merged[0].split("MERGE (n:")[1].startswith(("CitedPassage", "ConfigVersion", "Person"))


async def test_a_case_that_has_not_changed_is_not_loaded_again() -> None:
    trace = build(r.lm_rows())
    driver = Recording(stored=trace.hash)
    assert await trace_loader.load(driver, trace) is False
    assert driver.statements and all("DELETE" not in s for s, _ in driver.statements)
    assert await trace_loader.load(driver, trace, force=True) is True


def test_the_rulebook_reload_no_longer_wipes_the_whole_database() -> None:
    assert rulebook_loader.WIPE != "MATCH (n) DETACH DELETE n"
    for label in ("Passage", "Source", "Concept", "RulebookMeta"):
        assert f"n:{label}" in rulebook_loader.WIPE
    for trail in ("Trace", "Case", "CitedPassage", "ConfigVersion", "TraceMeta"):
        assert trail not in rulebook_loader.WIPE


async def test_why_prints_the_chain_and_what_people_did(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.services.graph import trace as cli

    async def fake(_: list[str] | None) -> list[Any]:
        return [build(r.pl_rows())]

    monkeypatch.setattr(cli, "build_traces", fake)
    assert await cli._why("LP-0001", r.FINDING, False) == 0
    out = capsys.readouterr().out
    assert "Flag" in out and "DI-CHK-02" in out and "lm-writer@5" in out
    assert "SignOff" in out and "Outcome" in out and "proceed" in out
    assert r.BORROWER not in out and r.AMOUNT not in out
    assert await cli._why("LP-0001", "no-such-id", False) == 1


async def test_list_names_the_ids_you_can_ask_about(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.services.graph import trace as cli

    async def fake(_: list[str] | None) -> list[Any]:
        return [build(r.lm_rows())]

    monkeypatch.setattr(cli, "build_traces", fake)
    assert await cli._list("LM-0001") == 0
    out = capsys.readouterr().out
    assert r.FINDING in out and r.FLAG in out and f"{r.RUN}|forbearance" in out
    assert "Line" not in out
