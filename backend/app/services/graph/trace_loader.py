"""Copy one case's trail into Neo4j. The copy is derived: a case is replaced whole when its hash
changes, and nothing else in the database (the rulebook, other cases) is touched."""

from __future__ import annotations

from typing import Any

from app.services.graph import trace_queries as q
from app.services.graph.trace_builder import LABELS, REL_TYPES, SHARED, Trace

CONSTRAINTS = tuple(
    f"CREATE CONSTRAINT trace_{label.lower()}_id IF NOT EXISTS "
    f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in LABELS
)

# Labels and link types cannot be parameters, so each gets its own statement; both come from the
# fixed lists in trace_builder and are checked again here.
_NODE = "UNWIND $rows AS r MERGE (n:{label} {{id: r.id}}) SET n:Trace, n += r.props"
_LINK = (
    "UNWIND $rows AS r MATCH (a:{a} {{id: r.from_id}}), (b:{b} {{id: r.to_id}}) "
    "MERGE (a)-[x:{type}]->(b) SET x += r.props"
)
# Only this case's own nodes. Shared nodes (settings versions, cited passages, people) carry no
# case_id and are merged by id, so they outlive any one case.
_DELETE = "MATCH (n:Trace {case_id: $case_id}) DETACH DELETE n"
_STAMP = "MERGE (m:TraceMeta {case_id: $case_id}) SET m.hash = $hash, m.ref = $ref"


async def stored_hash(driver: Any, case_id: str) -> str | None:
    async with driver.session(default_access_mode="READ") as session:
        result = await session.run(q.META, case_id=case_id)
        record = await result.single()
        return None if record is None else str(record["hash"])


async def load(driver: Any, trace: Trace, *, force: bool = False) -> bool:
    """Replace this case's copy with ``trace``. Returns False when it was already current."""
    if not force and await stored_hash(driver, trace.case_id) == trace.hash:
        return False
    async with driver.session() as session:
        for statement in CONSTRAINTS:
            await session.run(statement)
        await session.run(_DELETE, case_id=trace.case_id)
        by_label: dict[str, list[dict[str, Any]]] = {}
        for node in trace.nodes:
            assert node["label"] in LABELS
            by_label.setdefault(node["label"], []).append(node)
        # Shared nodes first, so a link to one always finds it.
        for label in sorted(by_label, key=lambda x: (x not in SHARED, x)):
            await session.run(_NODE.format(label=label), rows=by_label[label])
        by_kind: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for link in trace.links:
            assert link["type"] in REL_TYPES
            assert link["from_label"] in LABELS and link["to_label"] in LABELS
            kind = (link["type"], link["from_label"], link["to_label"])
            by_kind.setdefault(kind, []).append(link)
        for (rel, a, b), rows in sorted(by_kind.items()):
            await session.run(_LINK.format(type=rel, a=a, b=b), rows=rows)
        await session.run(_STAMP, case_id=trace.case_id, hash=trace.hash, ref=trace.case_ref)
    return True
