"""Search by meaning: the passages' vectors, held in memory, and a question compared with them.

One ``MeaningIndex`` per process. ``prepare`` brings ``rag_chunks`` up to date, embedding only new
or changed passages, and loads the vectors; the index is used only when every loaded passage has a
current vector. Only passage texts and the question are sent to be embedded, never case facts, and
every embedding goes through the LLM Gateway. Logs hold counts and error class names, never text.

A failed preparation is tried again in the background by a later search, once
``retry_after_seconds`` has passed; a changed embedding model starts one at once. Neither needs a
restart, and no search waits for it.

Similarity is the cosine, computed here (research R5 of specs/001-hybrid-guideline-search). It is
search relevance, not money or a ratio about a borrower, so it is a float.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Callable, Collection, Sequence
from typing import Literal, Protocol

from app.db.models.guidelines import EMBEDDING_DIMENSIONS
from app.llm.config import EmbeddingConfig, LLMConfig
from app.llm.embeddings import EmbeddingResult
from app.llm.gateway import get_gateway
from app.rag.config import get_rag_config
from app.rag.store import MeaningUnavailable, RagStore, get_rag_store
from app.rag.vectors import Part, PostgresVectorRepository, VectorRepository

log = logging.getLogger("app.rag.meaning")

PASSAGES_TASK = "embed_passages"
QUERY_TASK = "embed_query"
WARM_UP_TASK = "embed_warm_up"
State = Literal["idle", "preparing", "ready", "failed"]
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")


class EmbeddingGateway(Protocol):
    """The part of ``app.llm.gateway.Gateway`` that search by meaning uses."""

    @property
    def config(self) -> LLMConfig: ...

    async def embed(
        self, task: str, texts: Sequence[str], *, kind: Literal["documents", "query"]
    ) -> EmbeddingResult: ...


def _model_name(settings: EmbeddingConfig) -> str:
    return f"{settings.provider}:{settings.model}"


def _fits_the_table(settings: EmbeddingConfig) -> bool:
    return settings.dimensions in (None, EMBEDDING_DIMENSIONS)


def _unit(vector: list[float]) -> list[float]:
    length = math.sqrt(math.sumprod(vector, vector))
    return [x / length for x in vector] if length else vector


class MeaningIndex:
    def __init__(
        self,
        store: RagStore,
        gateway: EmbeddingGateway,
        repository: VectorRepository,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.state: State = "idle"
        self.reason: str | None = None  # why the last attempt failed
        self.model: str | None = None  # "<provider>:<model>" the vectors came from
        self.last_attempt: float | None = None
        self.task: asyncio.Task[State] | None = None  # a preparation running in the background
        self._store = store
        self._gateway = gateway
        self._repository = repository
        self._clock = clock
        self._vectors: dict[str, list[list[float]]] = {}  # unit vectors of each passage's parts

    def parts(self) -> list[Part]:
        """What is embedded for each passage (``passage_text`` in rag.yaml, research R3)."""
        mode = self._store.config.passage_text
        parts: list[Part] = []
        for pid in self._store.passage_ids():
            passage = self._store.raw(pid)
            assert passage is not None  # passage_ids() lists loaded passages
            head = f"{passage.section} {passage.heading}"
            if mode == "titled":
                title = self._store.source(passage.source_id).title
                texts = [f"{title} | {head}\n{passage.text}"]
            elif mode == "untitled":
                texts = [f"{head}\n{passage.text}"]
            else:
                texts = [f"{passage.heading}: {s}" for s in _SENTENCE_END.split(passage.text) if s]
            parts += [
                Part(pid, n, passage.source_id, passage.section, passage.heading, text)
                for n, text in enumerate(texts)
            ]
        return parts

    async def _embed_passages(self, texts: list[str]) -> list[list[float]]:
        result = await self._gateway.embed(PASSAGES_TASK, texts, kind="documents")
        return result.vectors

    async def _warm_up(self, text: str) -> None:
        """Open the connection to the embedding service before the first question needs it.

        With every passage already stored, nothing else has called the service yet, and the first
        call takes far longer than ``query_timeout_seconds`` allows a question. One passage is sent
        as a query and the result is thrown away. A failure changes nothing: the vectors are loaded,
        and a search that then fails falls back to keywords as usual.
        """
        try:
            async with asyncio.timeout(self._store.config.prepare_timeout_seconds):
                await self._gateway.embed(WARM_UP_TASK, [text], kind="query")
        except Exception as exc:
            log.warning("meaning search warm-up failed: %s", type(exc).__name__)

    def _begin(self) -> None:
        self.state, self.reason, self.last_attempt = "preparing", None, self._clock()

    def start(self) -> None:
        """Begin a preparation in the background, unless one is already running."""
        if self.task is not None and not self.task.done():
            return
        loop = asyncio.get_running_loop()
        self._begin()  # at once, so a search arriving now does not start a second one
        self.task = loop.create_task(self.prepare())

    async def prepare(self) -> State:
        """Bring the stored vectors up to date and load them. Never raises on a failure."""
        self._begin()
        try:
            settings = self._gateway.config.embeddings
            if settings is None:
                raise LookupError("no embeddings section")
            if not _fits_the_table(settings):
                raise MeaningUnavailable("model_mismatch")
            model = _model_name(settings)
            parts = self.parts()
            embedded = False

            async def embed(texts: list[str]) -> list[list[float]]:
                nonlocal embedded
                embedded = True
                return await self._embed_passages(texts)

            async with asyncio.timeout(self._store.config.prepare_timeout_seconds):
                vectors = await self._repository.sync(parts, model, embed)
            loaded: dict[str, list[list[float]]] = {}
            for part in parts:
                loaded.setdefault(part.passage_id, []).append(_unit(vectors[part.key]))
            if parts and not embedded:
                await self._warm_up(parts[0].text)
        except asyncio.CancelledError:
            self.state = "idle"
            raise
        except Exception as exc:
            self.state = "failed"
            if isinstance(exc, MeaningUnavailable):
                self.reason = exc.reason
            else:
                self.reason = "timeout" if isinstance(exc, TimeoutError) else "service_error"
            log.warning("meaning search not prepared: %s", type(exc).__name__)
            return self.state
        self._vectors, self.model, self.state = loaded, model, "ready"
        log.info("meaning search ready: %d passages, %d parts", len(loaded), len(parts))
        return self.state

    @property
    def unavailable(self) -> str | None:
        """Why the index cannot be used now, or None when it can."""
        if self.state == "ready":
            return None
        reasons = {"idle": "not_prepared", "preparing": "preparing"}
        return reasons.get(self.state) or self.reason or "service_error"

    async def matches(self, question: str, allowed: Collection[str]) -> list[tuple[str, float]]:
        """The ``allowed`` passages at or above ``min_similarity``, most similar first."""
        if reason := self.unavailable:
            self._retry_if_due()
            raise MeaningUnavailable(reason)
        settings = self._gateway.config.embeddings
        if settings is None or _model_name(settings) != self.model or not _fits_the_table(settings):
            self.start()  # vectors of another model are never compared
            raise MeaningUnavailable("model_mismatch")
        config = self._store.config
        async with asyncio.timeout(float(config.query_timeout_seconds)):
            result = await self._gateway.embed(QUERY_TASK, [question], kind="query")
        query = _unit(result.vectors[0])
        floor = float(config.min_similarity)
        found = [
            (pid, best)
            for pid, vectors in self._vectors.items()
            if pid in allowed and (best := max(math.sumprod(query, v) for v in vectors)) >= floor
        ]
        return sorted(found, key=lambda match: (-match[1], match[0]))

    def _retry_if_due(self) -> None:
        if self.state == "preparing":
            return
        waited = None if self.last_attempt is None else self._clock() - self.last_attempt
        if waited is None or waited >= self._store.config.retry_after_seconds:
            self.start()


def _attach(
    store: RagStore, gateway: EmbeddingGateway | None, repository: VectorRepository | None
) -> MeaningIndex:
    index = MeaningIndex(store, gateway or get_gateway(), repository or PostgresVectorRepository())
    store.meaning = index
    return index


def enable_meaning_search(
    store: RagStore | None = None,
    gateway: EmbeddingGateway | None = None,
    repository: VectorRepository | None = None,
) -> None:
    """At startup: attach a meaning index to the store and prepare it in the background.

    Does nothing while ``retrieval`` is ``lexical``, and never raises: without meaning search the
    store gives keyword results.
    """
    try:
        if (store.config if store else get_rag_config()).retrieval != "hybrid":
            return
        _attach(store or get_rag_store(), gateway, repository).start()
    except Exception as exc:
        log.warning("meaning search not switched on: %s", type(exc).__name__)


async def prepare(
    store: RagStore,
    gateway: EmbeddingGateway | None = None,
    repository: VectorRepository | None = None,
) -> State:
    """For command-line tools and tests: attach if needed, prepare and wait for the result."""
    index = store.meaning
    if not isinstance(index, MeaningIndex):
        index = _attach(store, gateway, repository)
    if index.task is not None and not index.task.done():
        return await index.task
    return await index.prepare()
