"""Corpus files to graph nodes and links. Pure: no Neo4j, no network, so most tests need no server.

Nodes hold IDs, titles, headings and labels, never passage text. ``content_hash`` stamps the copy
so a loader can tell whether the files changed since it was built.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.rag.concepts import ConceptIndex
from app.rag.sources import Passage, Source, links_of

# The relationship type of each link kind. A link runs from the passage that states it.
REL_TYPES = {
    "overrides": "OVERRIDES",
    "implements": "IMPLEMENTS",
    "refers_to": "REFERS_TO",
    "supersedes": "SUPERSEDES",
    "parent": "PARENT",
}


@dataclass(frozen=True)
class Rulebook:
    sources: list[dict[str, str]]
    passages: list[dict[str, Any]]
    concepts: list[dict[str, str]]
    links: list[dict[str, str]]  # {"from", "to", "type"} between passages
    about: list[dict[str, str]]  # {"passage", "concept"}
    broader: list[dict[str, str]]  # {"concept", "broader"}
    hash: str

    def counts(self) -> dict[str, int]:
        return {
            "sources": len(self.sources),
            "passages": len(self.passages),
            "concepts": len(self.concepts),
            "links": len(self.links),
            "about": len(self.about),
            "broader": len(self.broader),
        }


def build(
    sources: dict[str, Source], passages: dict[str, Passage], concepts: ConceptIndex | None
) -> Rulebook:
    src = [
        {"id": s.id, "title": s.title, "kind": s.kind, "label": s.label}
        for s in sorted(sources.values(), key=lambda s: s.id)
    ]
    psg = [
        {
            "id": p.id,
            "source_id": p.source_id,
            "section": p.section,
            "heading": p.heading,
            "topics": list(p.topics),
            "label": sources[p.source_id].label,
        }
        for p in sorted(passages.values(), key=lambda p: p.id)
    ]
    links = sorted(
        (
            {"from": p.id, "to": target, "type": REL_TYPES[kind]}
            for p in passages.values()
            for kind, targets in links_of(p).items()
            for target in targets
            if target in passages and target != p.id
        ),
        key=lambda link: (link["from"], link["type"], link["to"]),
    )
    con: list[dict[str, str]] = []
    about: list[dict[str, str]] = []
    broader: list[dict[str, str]] = []
    if concepts is not None:
        for c in sorted(concepts.file.concepts, key=lambda c: c.id):
            con.append({"id": c.id, "phrase": c.phrase})
            about += [{"passage": pid, "concept": c.id} for pid in c.passages if pid in passages]
            if c.broader:
                broader.append({"concept": c.id, "broader": c.broader})
    body = {"sources": src, "passages": psg, "concepts": con, "links": links, "about": about}
    body["broader"] = broader
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
    return Rulebook(src, psg, con, links, about, broader, digest)
