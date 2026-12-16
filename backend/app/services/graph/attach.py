"""Switch the guideline assistant's links to the Neo4j copy, when Neo4j is configured."""

from __future__ import annotations

import logging

from app.rag.store import RagStore, get_rag_store
from app.services.graph import driver as drv
from app.services.graph.neo4j_links import Neo4jLinks, SessionRunner

log = logging.getLogger("app.services.graph")


def enable_graph_links(store: RagStore | None = None) -> bool:
    """Point the store's links at Neo4j. A failure later falls back to memory per question, so
    this only needs the settings; it never connects here."""
    if not drv.configured():
        return False
    target = store or get_rag_store()
    target.links = Neo4jLinks(SessionRunner(drv.get_driver()))
    log.info("guideline links read from neo4j, with memory as the fallback")
    return True
