"""Links between passages, held in memory: the same links the Neo4j copy holds.

``LinkGraph.neighbours`` answers "what is attached to these passages?" from the passages' own
metadata (overrides, implements, refers_to, supersedes, parent), in both directions. It is the
fallback when Neo4j is not set up or does not answer, and what the tests use.

A ``Link``'s ``relation`` says what the linked passage is to the passage it was found from
(``via``): ``overrides`` means the linked passage overrides ``via``; ``overridden_by`` means ``via``
overrides it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.rag.sources import Passage, links_of

# What the linked passage is to the hit, in the order links are added when there are too many:
# an overlay that overrides a hit matters most.
RELATIONS = (
    "overrides",
    "overridden_by",
    "superseded_by",
    "supersedes",
    "refers_to",
    "referred_to_by",
    "implements",
    "implemented_by",
    "parent_of",
    "child_of",
)
# A link is written on its source passage: "this passage overrides that one". These say what each
# end is to the other: what the target is to the source, and what the source is to the target.
SEEN_FROM_SOURCE = {
    "overrides": "overridden_by",
    "implements": "implemented_by",
    "refers_to": "referred_to_by",
    "supersedes": "superseded_by",
    "parent": "parent_of",
}
SEEN_FROM_TARGET = {
    "overrides": "overrides",
    "implements": "implements",
    "refers_to": "refers_to",
    "supersedes": "supersedes",
    "parent": "child_of",
}
# How the prompt words a relation ("[2] overrides [1]").
PHRASES = {
    "overrides": "overrides",
    "overridden_by": "is overridden by",
    "superseded_by": "is replaced by",
    "supersedes": "replaces",
    "refers_to": "refers to",
    "referred_to_by": "is referred to by",
    "implements": "applies",
    "implemented_by": "is applied by",
    "parent_of": "contains",
    "child_of": "is part of",
    "concept": "is about the same concept as",
}


@dataclass(frozen=True)
class Link:
    passage_id: str
    relation: str  # one of RELATIONS, or "concept"
    via: str  # the passage it was found from
    hops: int = 1


class PassageLinks(Protocol):
    """What ``RagStore`` asks of a link source: the in-memory graph or the Neo4j copy."""

    name: str  # "memory" or "neo4j"

    async def neighbours(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        """Linked passages within ``max_hops`` of the given ones, not the given ones themselves."""
        ...


class LinkGraph:
    name = "memory"

    def __init__(self, passages: dict[str, Passage]) -> None:
        self._edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for p in passages.values():
            for kind, targets in links_of(p).items():
                for target in targets:
                    if target not in passages or target == p.id:
                        continue  # a dangling link is for the linter, not for search
                    # Found from p, the target is what SEEN_FROM_SOURCE says; found from the
                    # target, p is what SEEN_FROM_TARGET says.
                    self._edges[p.id].append((SEEN_FROM_SOURCE[kind], target))
                    self._edges[target].append((SEEN_FROM_TARGET[kind], p.id))

    def neighbours_now(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        seen = set(passage_ids)
        found: list[Link] = []
        frontier = list(passage_ids)
        for hop in range(1, max_hops + 1):
            nxt: list[str] = []
            for pid in frontier:
                for relation, other in self._edges.get(pid, ()):
                    if other in seen:
                        continue
                    seen.add(other)
                    found.append(Link(other, relation, pid, hop))
                    nxt.append(other)
            frontier = nxt
        order = {r: i for i, r in enumerate(RELATIONS)}
        return sorted(found, key=lambda link: (link.hops, order.get(link.relation, 99)))

    async def neighbours(self, passage_ids: Sequence[str], max_hops: int) -> list[Link]:
        return self.neighbours_now(passage_ids, max_hops)
