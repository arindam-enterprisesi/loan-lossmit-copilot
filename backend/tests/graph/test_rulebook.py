"""The rulebook graph: the builder (no server), the Neo4j reader against canned rows, and a live
round trip that runs only when NEO4J_URI is set (CI starts a Neo4j service)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from app.rag.links import LinkGraph
from app.rag.store import get_rag_store
from app.services.graph import rulebook_queries as q
from app.services.graph.neo4j_links import Neo4jLinks
from app.services.graph.rebuild import current_rulebook

STORE = get_rag_store()
PASSAGES = {pid: STORE.raw(pid) for pid in STORE.passage_ids()}


def test_the_rulebook_holds_every_passage_and_every_resolved_link_once() -> None:
    book = current_rulebook()
    assert len(book.passages) == len(PASSAGES) and len(book.sources) == len(STORE.source_info())
    assert {
        "from": "lender-overlay.LO-1",
        "to": "fnma-sg.B3-3.1-01.variable",
        "type": "OVERRIDES",
    } in book.links
    assert len({(x["from"], x["to"], x["type"]) for x in book.links}) == len(book.links)
    assert {"concept": "overtime_income", "broader": "variable_income"} in book.broader


def test_the_rulebook_holds_ids_and_headings_but_no_passage_text() -> None:
    book = current_rulebook()
    assert set(book.passages[0]) == {"id", "source_id", "section", "heading", "topics", "label"}


def test_the_hash_is_stable_and_changes_with_the_content() -> None:
    first, second = current_rulebook(), current_rulebook()
    assert first.hash == second.hash and len(first.hash) == 64
    other = LinkGraph(PASSAGES)  # not the builder: just proves the objects differ
    assert other is not None
    from app.services.graph.rulebook_builder import build

    smaller = build({s.id: s for s in STORE.source_info()}, dict(list(PASSAGES.items())[:5]), None)  # type: ignore[arg-type]
    assert smaller.hash != first.hash


def test_the_hop_count_is_checked_before_it_goes_into_the_query() -> None:
    assert "*1..2]" in q.neighbours(2)
    for bad in (0, 4, "1; MATCH (n) DETACH DELETE n"):
        with pytest.raises(ValueError):
            q.neighbours(bad)  # type: ignore[arg-type]
    assert (
        "DELETE" not in q.NEIGHBOURS and "CREATE" not in q.NEIGHBOURS and "SET " not in q.NEIGHBOURS
    )


class Canned:
    """Rows the way Neo4j would return them for the overlay question."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows, self.seen = rows, []

    async def run(self, query: str, **parameters: Any) -> list[dict[str, Any]]:
        self.seen.append((query, parameters))
        return self.rows


async def test_rows_from_neo4j_become_the_same_links_as_memory() -> None:
    rows = [
        {
            "id": "lender-overlay.LO-1",
            "type": "OVERRIDES",
            "other_is_source": True,
            "via": "fnma-sg.B3-3.1-01.variable",
            "hops": 1,
        },
        {
            "id": "lender-overlay.LO-1",
            "type": "OVERRIDES",
            "other_is_source": True,
            "via": "fnma-sg.B3-3.1-01.variable",
            "hops": 2,
        },  # the same passage again, a longer way
    ]
    runner = Canned(rows)
    got = await Neo4jLinks(runner).neighbours(["fnma-sg.B3-3.1-01.variable"], 1)
    memory = await LinkGraph(PASSAGES).neighbours(["fnma-sg.B3-3.1-01.variable"], 1)  # type: ignore[arg-type]
    assert [(link.passage_id, link.relation) for link in got] == [
        ("lender-overlay.LO-1", "overrides")
    ]
    assert ("lender-overlay.LO-1", "overrides") in {(m.passage_id, m.relation) for m in memory}
    assert runner.seen[0][1] == {"ids": ["fnma-sg.B3-3.1-01.variable"]}


async def test_a_link_that_runs_into_the_hit_is_read_from_the_other_side() -> None:
    row = {
        "id": "fnma-sg.B3-3.1-01.variable",
        "type": "OVERRIDES",
        "other_is_source": False,
        "via": "lender-overlay.LO-1",
        "hops": 1,
    }
    [link] = await Neo4jLinks(Canned([row])).neighbours(["lender-overlay.LO-1"], 1)
    assert link.relation == "overridden_by"


def test_the_dry_run_needs_no_server(capsys: pytest.CaptureFixture[str]) -> None:
    from app.services.graph.rebuild import main

    assert main(["--rulebook", "--dry-run"]) == 0
    assert "rulebook" in capsys.readouterr().out


needs_neo4j = pytest.mark.skipif(not os.environ.get("NEO4J_URI"), reason="NEO4J_URI is not set")


@needs_neo4j
async def test_the_copy_in_neo4j_answers_like_memory() -> None:
    from app.services.graph import driver as drv
    from app.services.graph.neo4j_links import SessionRunner
    from app.services.graph.rulebook_loader import load

    book = current_rulebook()
    try:
        try:
            await drv.get_driver().verify_connectivity()
        except Exception as exc:
            # A developer who set NEO4J_URI but has not started Neo4j gets a skip; CI (which starts
            # the service) must not pass without it.
            if os.environ.get("CI"):
                raise
            pytest.skip(f"Neo4j is not reachable at NEO4J_URI: {type(exc).__name__}")
        await load(drv.get_driver(), book, force=True)
        assert await load(drv.get_driver(), book) is False  # already current
        links = Neo4jLinks(SessionRunner(drv.get_driver()))
        ids = ["fnma-sg.B3-3.1-01.variable", "fnma-svc.D2-3.2-02"]
        got = {(x.passage_id, x.relation) for x in await links.neighbours(ids, 1)}
        memory = {(x.passage_id, x.relation) for x in await LinkGraph(PASSAGES).neighbours(ids, 1)}  # type: ignore[arg-type]
        assert got == memory
    finally:
        await drv.close_driver()
