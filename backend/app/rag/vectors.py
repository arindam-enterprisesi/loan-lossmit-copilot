"""The stored vectors of the guideline passages: ``rag_chunks`` (migration 0034).

A row holds one embedded part of a passage, with the hash of the text it came from and the model
that made the vector. It is used only while both still match, so rows left by a removed or shortened
passage are never read.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.guidelines import RagChunk
from app.db.session import get_sessionmaker

# Held until the transaction ends, so the API and the worker starting together embed a passage once.
LOCK = sa.text("SELECT pg_advisory_xact_lock(hashtext('rag_chunks'))")

Key = tuple[str, int]  # (passage_id, part_no)
Embed = Callable[[list[str]], Awaitable[list[list[float]]]]


@dataclass(frozen=True)
class Part:
    """One text to embed: a passage, or a part of one."""

    passage_id: str
    part_no: int
    source_id: str
    section: str
    heading: str
    text: str

    @property
    def key(self) -> Key:
        return self.passage_id, self.part_no

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


class VectorRepository(Protocol):
    async def sync(self, parts: Sequence[Part], model: str, embed: Embed) -> dict[Key, list[float]]:
        """The vector of every part given, embedding only those that have no current one."""
        ...


class MemoryVectorRepository:
    """Vectors held for the life of a process: the evaluation and the tests need no database."""

    def __init__(self) -> None:
        self._rows: dict[Key, tuple[str, str, list[float]]] = {}  # hash, model, vector

    async def sync(self, parts: Sequence[Part], model: str, embed: Embed) -> dict[Key, list[float]]:
        stale = [
            p
            for p in parts
            if (row := self._rows.get(p.key)) is None or row[:2] != (p.content_hash, model)
        ]
        if stale:
            for part, vector in zip(stale, await embed([p.text for p in stale]), strict=True):
                self._rows[part.key] = (part.content_hash, model, vector)
        return {p.key: self._rows[p.key][2] for p in parts}


class PostgresVectorRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._sessions = sessions

    async def sync(self, parts: Sequence[Part], model: str, embed: Embed) -> dict[Key, list[float]]:
        sessions = self._sessions or get_sessionmaker()
        async with sessions() as session, session.begin():
            await session.execute(LOCK)
            rows = await session.scalars(
                sa.select(RagChunk).where(RagChunk.passage_id.in_({p.passage_id for p in parts}))
            )
            stored = {(row.passage_id, row.part_no): row for row in rows}
            found: dict[Key, list[float]] = {}
            stale: list[Part] = []
            for part in parts:
                row = stored.get(part.key)
                if row and (row.content_hash, row.embedding_model) == (part.content_hash, model):
                    found[part.key] = [float(x) for x in row.embedding]
                else:
                    stale.append(part)
            if stale:
                vectors = await embed([p.text for p in stale])
                for part, vector in zip(stale, vectors, strict=True):
                    row = stored.get(part.key)
                    if row is None:
                        row = RagChunk(passage_id=part.passage_id, part_no=part.part_no)
                        session.add(row)
                    else:
                        row.updated_at = sa.func.now()
                    row.source_id = part.source_id
                    row.section = part.section
                    row.heading = part.heading
                    row.text = part.text
                    row.content_hash = part.content_hash
                    row.embedding_model = model
                    row.embedding = vector
                    found[part.key] = vector
            return found
