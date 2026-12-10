"""Copy the rulebook into Neo4j. The copy is derived and replaced whole when the files change."""

from __future__ import annotations

from typing import Any

from app.services.graph import rulebook_queries as q
from app.services.graph.rulebook_builder import Rulebook

CONSTRAINTS = (
    "CREATE CONSTRAINT passage_id IF NOT EXISTS FOR (p:Passage) REQUIRE p.id IS UNIQUE",
    "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT concept_id IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE",
)

# One statement per kind of node or link, all parameterised. Relationship types cannot be
# parameters, so each type has its own statement.
_LINK = (
    "UNWIND $rows AS r MATCH (a:Passage {{id: r.from}}), (b:Passage {{id: r.to}}) "
    "MERGE (a)-[:{type}]->(b)"
)
# Only the rulebook's own labels: the case trail lives in the same database and must survive.
WIPE = "MATCH (n) WHERE n:Passage OR n:Source OR n:Concept OR n:RulebookMeta DETACH DELETE n"
LINK_TYPES = ("OVERRIDES", "IMPLEMENTS", "REFERS_TO", "SUPERSEDES", "PARENT")


async def stored_hash(driver: Any) -> str | None:
    async with driver.session(default_access_mode="READ") as session:
        result = await session.run(q.META)
        record = await result.single()
        return None if record is None else str(record["hash"])


async def load(driver: Any, rulebook: Rulebook, *, force: bool = False) -> bool:
    """Replace the copy with ``rulebook``. Returns False when it was already current."""
    if not force and await stored_hash(driver) == rulebook.hash:
        return False
    async with driver.session() as session:
        for statement in CONSTRAINTS:
            await session.run(statement)
        await session.run(WIPE)
        await session.run(
            "UNWIND $rows AS r CREATE (:Source {id: r.id, title: r.title, kind: r.kind, "
            "label: r.label})",
            rows=rulebook.sources,
        )
        await session.run(
            "UNWIND $rows AS r CREATE (p:Passage {id: r.id, section: r.section, "
            "heading: r.heading, topics: r.topics, label: r.label}) "
            "WITH p, r MATCH (s:Source {id: r.source_id}) CREATE (p)-[:IN_SOURCE]->(s)",
            rows=rulebook.passages,
        )
        await session.run(
            "UNWIND $rows AS r CREATE (:Concept {id: r.id, phrase: r.phrase})",
            rows=rulebook.concepts,
        )
        for rel in LINK_TYPES:
            rows = [link for link in rulebook.links if link["type"] == rel]
            if rows:
                await session.run(_LINK.format(type=rel), rows=rows)
        await session.run(
            "UNWIND $rows AS r MATCH (p:Passage {id: r.passage}), (c:Concept {id: r.concept}) "
            "MERGE (p)-[:ABOUT]->(c)",
            rows=rulebook.about,
        )
        await session.run(
            "UNWIND $rows AS r MATCH (a:Concept {id: r.concept}), (b:Concept {id: r.broader}) "
            "MERGE (a)-[:BROADER]->(b)",
            rows=rulebook.broader,
        )
        await session.run(
            "MERGE (m:RulebookMeta {id: 'rulebook'}) SET m.hash = $hash", hash=rulebook.hash
        )
    return True
