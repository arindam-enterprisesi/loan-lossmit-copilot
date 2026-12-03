"""Test helpers: a stand-in embedding provider whose similarities the test chooses (it never calls
a model), and a store that searches by keywords only.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping

from app.llm.config import EmbeddingConfig, LLMConfig
from app.llm.embeddings import Embedder
from app.llm.gateway import Gateway
from app.llm.types import ProviderAdapter
from app.rag.store import RagStore, build_store
from tests.llm.fakes import fake_config

DIMENSIONS = 1024
MODEL = "fake-embed"


def lexical_store() -> RagStore:
    """A keyword-only store, whatever ``rag.yaml`` says."""
    base = build_store()
    return build_store(config=base.config.model_copy(update={"retrieval": "lexical"}))


def vector(similarity: float, dimension: int = DIMENSIONS) -> list[float]:
    """A unit vector whose cosine with the fake question vector is ``similarity``."""
    values = [0.0] * dimension
    values[0] = similarity
    values[1] = math.sqrt(1 - similarity**2)
    return values


class FakeEmbeddings:
    """Every question gets the same vector. A passage's vector has the similarity of the first
    rule whose substring its text holds, else 0."""

    def __init__(
        self, similarities: Mapping[str, float] | None = None, *, dimension: int = DIMENSIONS
    ) -> None:
        self.similarities = dict(similarities or {})
        self.dimension = dimension
        self.documents: list[str] = []
        self.queries: list[str] = []
        self.calls = 0
        self.fail: Exception | None = None
        self.delay = 0.0

    async def _call(self) -> None:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail is not None:
            raise self.fail

    def _document(self, text: str) -> list[float]:
        for part, similarity in self.similarities.items():
            if part in text:
                return vector(similarity, self.dimension)
        return vector(0.0, self.dimension)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        await self._call()
        self.documents.extend(texts)
        return [self._document(t) for t in texts]

    async def aembed_query(self, text: str) -> list[float]:
        await self._call()
        self.queries.append(text)
        return vector(1.0, self.dimension)


def embedding_config(model: str = MODEL, dimensions: int = DIMENSIONS) -> LLMConfig:
    settings = EmbeddingConfig(provider="fake", model=model, dimensions=dimensions)
    return fake_config().model_copy(update={"embeddings": settings})


def meaning_gateway(
    embeddings: FakeEmbeddings,
    *,
    adapters: Mapping[str, ProviderAdapter] | None = None,
    config: LLMConfig | Callable[[], LLMConfig] | None = None,
) -> Gateway:
    """A gateway whose embedding provider is ``embeddings``."""
    return Gateway(
        adapters or {},
        config or embedding_config(),
        embedder_factory=lambda cfg: Embedder(cfg, {"fake": lambda _: embeddings}),
    )
