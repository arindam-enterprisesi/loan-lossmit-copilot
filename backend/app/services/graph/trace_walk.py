"""The "why" walk over a built trail, with no server. ``trace_queries.WHY`` is the same walk in
Cypher; a live test checks the two agree."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from app.services.graph.trace_builder import EVIDENCE_LINKS, Trace


@dataclass(frozen=True)
class Step:
    label: str
    id: str
    hops: int
    props: dict[str, Any]


def why(trace: Trace, start_id: str, max_hops: int = 6) -> list[Step]:
    """Everything ``start_id`` rests on, nearest first: evidence lines, calculations, the rule or
    guideline passage, the settings versions, the agent run and prompt. Starts nowhere if the id
    is not in the trail."""
    nodes = {n["id"]: n for n in trace.nodes}
    if start_id not in nodes:
        return []
    out: dict[str, list[str]] = {}
    for link in trace.links:
        if link["type"] in EVIDENCE_LINKS:
            out.setdefault(link["from_id"], []).append(link["to_id"])
    seen = {start_id: 0}
    queue: deque[str] = deque([start_id])
    while queue:
        here = queue.popleft()
        if seen[here] >= max_hops:
            continue
        for nxt in out.get(here, []):
            if nxt not in seen:
                seen[nxt] = seen[here] + 1
                queue.append(nxt)
    steps = [Step(nodes[i]["label"], i, h, nodes[i]["props"]) for i, h in seen.items()]
    return sorted(steps, key=lambda s: (s.hops, s.label, s.id))


def reached_reports(steps: list[Step]) -> list[str]:
    return [s.id for s in steps if s.label == "Report"]


def sign_offs(trace: Trace, report_ids: list[str]) -> list[dict[str, Any]]:
    """The sign-offs and recorded outcomes on those reports: what people did with them."""
    nodes = {n["id"]: n for n in trace.nodes}
    rows: list[dict[str, Any]] = []
    for link in trace.links:
        if link["type"] in {"OF", "FOR"} and link["to_id"] in report_ids:
            node = nodes[link["from_id"]]
            rows.append(
                {
                    "report_id": link["to_id"],
                    "kind": node["label"],
                    "id": node["id"],
                    **node["props"],
                }
            )
    return sorted(rows, key=lambda r: (r["report_id"], r["kind"], r["id"]))
