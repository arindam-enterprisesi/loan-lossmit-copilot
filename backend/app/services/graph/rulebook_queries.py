"""The fixed Cypher the assistant runs. Read-only; the only value put into the text is an integer
hop count, checked first; everything else is a parameter. No model writes Cypher."""

from __future__ import annotations

NEIGHBOURS = """
MATCH (start:Passage) WHERE start.id IN $ids
MATCH path = (start)-[:OVERRIDES|IMPLEMENTS|REFERS_TO|SUPERSEDES|PARENT*1..{hops}]-(other:Passage)
WHERE NOT other.id IN $ids
WITH other, path, length(path) AS hops, relationships(path)[-1] AS last,
     nodes(path)[-2] AS via
RETURN other.id AS id, type(last) AS type, startNode(last).id = other.id AS other_is_source,
       via.id AS via, hops
ORDER BY hops
"""

CONCEPT_PASSAGES = """
MATCH (c:Concept) WHERE c.id IN $ids
OPTIONAL MATCH (c)-[:BROADER*0..1]->(w:Concept)
WITH collect(DISTINCT c) + collect(DISTINCT w) AS wanted
UNWIND wanted AS concept
MATCH (p:Passage)-[:ABOUT]->(concept)
RETURN DISTINCT p.id AS id
"""

META = "MATCH (m:RulebookMeta {id: 'rulebook'}) RETURN m.hash AS hash"


def neighbours(max_hops: int) -> str:
    if not isinstance(max_hops, int) or not 1 <= max_hops <= 3:
        raise ValueError("max_hops must be an integer from 1 to 3")
    return NEIGHBOURS.replace("{hops}", str(max_hops))
