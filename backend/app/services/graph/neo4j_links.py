"""``PassageLinks`` backed by the Neo4j copy. Same answers as ``app.rag.links.LinkGraph``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from app.rag.links import RELATIONS, SEEN_FROM_SOURCE, SEEN_FROM_TARGET, Link
from app.services.graph import rulebook_queries as q

_KIND = {
    "OVERRIDES": "overrides",
    "IMPLEMENTS": "implements",
    "REFERS_TO": "refers_to",
    "SUPERSEDES": "supersedes",
    "PARENT": "parent",
}


class Runner(Protocol):
    """Runs a read-only query and returns its rows (a Neo4j session, or a stand-in in tests)."""

    async def run(self, query: str, **parameters: Any) -> list[dict[str, Any]]: ...


class Neo4jLinks:
    name = "neo4j"

    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    async def neighbours(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        rows = await self._runner.run(q.neighbours(max_hops), ids=list(passage_ids))
        seen: set[str] = set()
        found: list[Link] = []
        for row in rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            kind = _KIND[row["type"]]
            # The linked passage is the source of the link when the link runs out of it.
            relation = (SEEN_FROM_TARGET if row["other_is_source"] else SEEN_FROM_SOURCE)[kind]
            found.append(Link(row["id"], relation, row["via"], int(row["hops"])))
        order = {r: i for i, r in enumerate(RELATIONS)}
        return sorted(found, key=lambda link: (link.hops, order.get(link.relation, 99)))


class SessionRunner:
    """A read-only Neo4j session per query."""

    def __init__(self, driver: Any) -> None:
        self._driver = driver

    async def run(self, query: str, **parameters: Any) -> list[dict[str, Any]]:
        async with self._driver.session(default_access_mode="READ") as session:
            result = await session.run(query, **parameters)
            return [dict(record) async for record in result]
