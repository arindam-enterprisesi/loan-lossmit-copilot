"""The guideline index: every loaded passage, searchable, behind the ``PassageStore`` protocol.

Retrieval (Feature Design 5.4 steps 2 to 4) runs in code:

* a question that names a section ("B3-3.1-01", "5303.1", "1024.41(b)") gets that section first;
* the rest is BM25 over each passage's heading and text;
* a passage whose matched words carry less than ``min_coverage`` of the question's term weight is
  dropped before the model sees anything. With nothing left, the answer is "no supporting passage
  found" and no model is called.

``search`` is that keyword search. ``retrieve`` is what callers use: when search by meaning has
been switched on (``app.rag.meaning``) it combines both rankings (``app.rag.hybrid``), and
otherwise it returns the keyword results. Its record says which of the two happened.

Two steps wrap that (guideline-graph-rag). Before searching, an alias ("DTI") is replaced by the
phrase the corpus uses (``app.rag.concepts``). After ranking, passages linked to the hits (one that
overrides a hit, one the hit refers to, the passages of a matched concept) are added, up to
``expand_limit`` and only from the question's source set (``app.rag.links``, or the Neo4j copy of
the same links). Neither step runs when search found nothing, so "no passage, no model call" holds.

The scores are search relevance, not money or a ratio about a borrower, so they are floats.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol

from app.rag.concepts import ConceptIndex, Rewrite, load_concepts
from app.rag.config import RagConfig, get_rag_config
from app.rag.hybrid import fuse
from app.rag.links import Link, LinkGraph, PassageLinks
from app.rag.sources import SOURCE_SETS, Passage, Source, load_all, sources_dir
from app.services.guidelines import GuidelinePassage, GuidelineSource

log = logging.getLogger("app.rag.store")

STOPWORDS = frozenset(
    """
    a about above after all also an and any are as at be been before being both but by can
    could did do does doing for from had has have having how i if in into is it its may me
    might more most must my no nor not of on or our out over own same shall should so some such
    than that the their them then there these they this those through to too under until up
    very was we were what when where which while who whom why will with would you your please
    tell explain describe guidance guide rule rules say says said evaluate evaluated evaluation
    consider considered treat treated handle handled work works apply applies use used using
    need needs needed require requires required requirement requirements happen happens
    """.split()  # noqa: SIM905
)
_WORD = re.compile(r"[a-z0-9]+")
_REG_X_PREFIX = "reg-x-"
_SECTION_REF = re.compile(r"\b(?:[A-Z]\d+-\d+(?:\.\d+)*(?:-\d+)?|\d{4}\.\d+(?:\([a-z]\))?)", re.I)


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def terms(text: str) -> list[str]:
    """Search words: lower case, stemmed, without stop words or bare numbers."""
    return [stem(w) for w in _WORD.findall(text.lower()) if w not in STOPWORDS and not w.isdigit()]


@dataclass(frozen=True)
class Hit:
    passage: Passage
    source: Source
    score: float  # keyword (BM25) score; 0 for a section named or a passage found only by meaning
    coverage: float
    direct: bool = False  # the question named this section
    similarity: float | None = None  # cosine similarity, when found by meaning
    fused: float | None = None  # fused rank score; none in keyword-only results
    found_by: tuple[str, ...] = ()  # "section", "words", "meaning", "graph"
    # For a passage added from the links: the passage (or concept) it was found from, and what it
    # is to it (see app.rag.links). Empty for a search hit.
    linked_from: str | None = None
    relation: str | None = None


@dataclass(frozen=True)
class SearchRecord:
    """How one search ran, for the audit trail. IDs and scores, never text."""

    mode: Literal["hybrid", "keyword_only"]
    # Why keywords only: disabled, not_prepared, preparing, service_error, timeout, model_mismatch.
    reason: str | None
    model: str | None  # the embedding model, when hybrid
    settings_version: str
    passages: list[dict[str, Any]]
    concepts: list[str] = field(default_factory=list)  # concepts an alias in the question matched
    links: str | None = None  # where links came from: "memory", "neo4j", or why memory was used

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Retrieval:
    hits: list[Hit]
    record: SearchRecord


class MeaningUnavailable(Exception):
    """Search by meaning cannot be used now; ``reason`` goes into the search record."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class MeaningSearch(Protocol):
    """``app.rag.meaning.MeaningIndex``."""

    model: str | None

    @property
    def unavailable(self) -> str | None:
        """Why it cannot be used now, or None when it can."""
        ...

    async def matches(self, question: str, allowed: Collection[str]) -> list[tuple[str, float]]:
        """The ``allowed`` passages similar enough in meaning, best first."""
        ...


class RagStore:
    """Every loaded passage. Implements ``app.services.guidelines.PassageStore``."""

    def __init__(
        self,
        sources: dict[str, Source],
        passages: dict[str, Passage],
        config: RagConfig | None = None,
        concepts: ConceptIndex | None = None,
    ) -> None:
        self.config = config or get_rag_config()
        self.meaning: MeaningSearch | None = None  # attached by app.rag.meaning
        # In-memory links are always there; a Neo4j-backed source may replace `links`
        # (app.services.graph).
        self.memory_links: PassageLinks = LinkGraph(passages)
        self.links: PassageLinks = self.memory_links
        self.concepts = concepts
        self._sources = sources
        self._passages = passages
        # The source title is indexed with each passage: "under Sample Investor A" or "Freddie Mac"
        # then finds that source's sections.
        self._docs = {
            pid: terms(f"{sources[p.source_id].title} {p.heading} {p.text}")
            for pid, p in passages.items()
        }
        self._lengths = {pid: len(words) for pid, words in self._docs.items()}
        self._avg = sum(self._lengths.values()) / max(len(self._lengths), 1)
        df: Counter[str] = Counter()
        for words in self._docs.values():
            df.update(set(words))
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._unseen_idf = math.log(1 + (n + 0.5) / 0.5)
        self._tf = {pid: Counter(words) for pid, words in self._docs.items()}

    # --- the PassageStore protocol (read side, used by GET /guidelines/...) -----------------

    def sources(self) -> list[GuidelineSource]:
        return [
            GuidelineSource(
                id=s.id,
                title=s.title,
                kind=s.kind,
                label=s.label,
                passage_count=sum(1 for p in self._passages.values() if p.source_id == s.id),
            )
            for s in self._sources.values()
        ]

    def passage(self, passage_id: str) -> GuidelinePassage | None:
        found = self._passages.get(passage_id)
        if found is None:
            return None
        source = self._sources[found.source_id]
        return GuidelinePassage(
            id=found.id,
            source_id=source.id,
            source_title=source.title,
            heading=found.heading,
            text=found.text,
            label=source.label,
        )

    def passage_ids(self) -> list[str]:
        return list(self._passages)

    # --- more detail for the assistant --------------------------------------------------------

    def source(self, source_id: str) -> Source:
        return self._sources[source_id]

    def raw(self, passage_id: str) -> Passage | None:
        return self._passages.get(passage_id)

    def notice(self, passage_id: str) -> str | None:
        found = self._passages.get(passage_id)
        return self._sources[found.source_id].notice if found else None

    def source_info(self) -> list[Source]:
        return list(self._sources.values())

    # --- search -------------------------------------------------------------------------------

    def allowed(self, source_set: str) -> set[str]:
        """The passages a source set answers from."""
        kinds = SOURCE_SETS[source_set]
        return {
            pid for pid, p in self._passages.items() if self._sources[p.source_id].kind in kinds
        }

    def named_sections(self, question: str, allowed: Iterable[str]) -> list[str]:
        """Passages the question names by section ("B3-3.1-01", "1024.41(b)")."""
        wanted = {m.group(0).lower() for m in _SECTION_REF.finditer(question)}
        found: list[str] = []
        for pid in allowed:
            p = self._passages[pid]
            names = {p.section.lower(), p.section.split(".")[0].lower()}
            if p.source_id.startswith(_REG_X_PREFIX):
                number = p.source_id.removeprefix(_REG_X_PREFIX).replace("-", ".")
                names.add(f"{number}({p.section.split('.')[0].lower()})")
            if names & wanted:
                found.append(pid)
        return found

    def _scope(self, source_set: str, k: int | None) -> tuple[int, set[str]]:
        if source_set not in SOURCE_SETS:
            raise ValueError(f"unknown source set {source_set!r}")
        return k or self.config.top_k, self.allowed(source_set)

    def _keyword_hits(self, question: str, allowed: set[str]) -> list[Hit]:
        """Every allowed passage that passes ``min_coverage``, best first."""
        query = list(dict.fromkeys(terms(question)))
        weights = {t: self._idf.get(t, self._unseen_idf) for t in query}
        # A word no loaded source uses ("jumbo") counts against every passage. A word that only
        # other source sets use ("bank statement" when asking Regulation X) does not.
        in_set = set().union(*(self._tf[pid].keys() for pid in allowed)) if allowed else set()
        total = sum(w for t, w in weights.items() if t in in_set or t not in self._idf)
        k1, b = float(self.config.bm25_k1), float(self.config.bm25_b)
        hits: list[Hit] = []
        for pid in allowed:
            tf = self._tf[pid]
            matched = [t for t in query if tf[t]]
            if not matched:
                continue
            score = 0.0
            for t in matched:
                f = tf[t]
                norm = 1 - b + b * self._lengths[pid] / self._avg
                score += weights[t] * f * (k1 + 1) / (f + k1 * norm)
            coverage = sum(weights[t] for t in matched) / total if total else 0.0
            hits.append(self._hit(pid, score, coverage, found_by=("words",)))
        kept = [h for h in hits if h.coverage >= float(self.config.min_coverage)]
        return sorted(kept, key=lambda h: (-h.score, h.passage.id))

    def _hit(
        self,
        passage_id: str,
        score: float = 0.0,
        coverage: float = 0.0,
        *,
        direct: bool = False,
        found_by: tuple[str, ...] = (),
    ) -> Hit:
        p = self._passages[passage_id]
        return Hit(p, self._sources[p.source_id], score, coverage, direct, found_by=found_by)

    def _section_hits(self, question: str, allowed: set[str]) -> list[Hit]:
        return [
            self._hit(pid, 0.0, 1.0, direct=True, found_by=("section",))
            for pid in self.named_sections(question, allowed)
        ]

    @staticmethod
    def _combine(sections: Sequence[Hit], keywords: Sequence[Hit], k: int) -> list[Hit]:
        named = {h.passage.id for h in sections}
        return [*sections, *(h for h in keywords if h.passage.id not in named)][:k]

    def search(self, question: str, source_set: str = "all", k: int | None = None) -> list[Hit]:
        """Keyword search: sections the question names, then BM25."""
        k, allowed = self._scope(source_set, k)
        return self._combine(
            self._section_hits(question, allowed), self._keyword_hits(question, allowed), k
        )

    async def retrieve(
        self, question: str, source_set: str = "all", k: int | None = None
    ) -> Retrieval:
        """Keyword and meaning results combined; keyword results alone when meaning search is
        not available. A failure of meaning search or of the links is recorded, never raised."""
        k, allowed = self._scope(source_set, k)
        rewrite = self._rewrite(question)
        hits, reason = await self._ranked(rewrite.question, allowed, k)
        hits, links_used = await self._expand(hits, rewrite, allowed)
        return self._retrieval(hits, reason, rewrite, links_used)

    def _rewrite(self, question: str) -> Rewrite:
        if self.concepts is None or not self.config.alias_expand:
            return Rewrite(question)
        return self.concepts.rewrite(question)

    async def _ranked(
        self, question: str, allowed: set[str], k: int
    ) -> tuple[list[Hit], str | None]:
        """The ranked hits and the reason meaning search was not used (None when it was)."""
        sections = self._section_hits(question, allowed)
        keywords = self._keyword_hits(question, allowed)
        plain = self._combine(sections, keywords, k)
        if self.meaning is None:
            return plain, "disabled" if self.config.retrieval == "lexical" else "not_prepared"
        # No word to match and no section named: nothing to search for, so nothing to embed.
        if not sections and not terms(question):
            return plain, self.meaning.unavailable
        try:
            matches = await self.meaning.matches(question, allowed)
        except MeaningUnavailable as exc:
            return plain, exc.reason
        except Exception as exc:
            log.warning("search by meaning failed: %s", type(exc).__name__)
            return plain, "timeout" if isinstance(exc, TimeoutError) else "service_error"
        known = {h.passage.id: h for h in (*keywords, *sections)}
        fused = fuse(
            [h.passage.id for h in sections],
            [h.passage.id for h in keywords],
            matches,
            k=k,
            rrf_k=self.config.rrf_k,
            keyword_weight=float(self.config.keyword_weight),
            meaning_weight=float(self.config.meaning_weight),
        )
        hits = [
            replace(
                known.get(f.passage_id) or self._hit(f.passage_id),
                similarity=f.similarity,
                fused=f.fused,
                found_by=f.found_by,
            )
            for f in fused
        ]
        return hits, None

    async def _expand(
        self, hits: list[Hit], rewrite: Rewrite, allowed: set[str]
    ) -> tuple[list[Hit], str | None]:
        """Add linked passages after the ranking. Returns the hits and where the links came from."""
        limit = self.config.expand_limit
        if not self.config.graph_expand or not hits or limit == 0:
            return hits, None
        have = {h.passage.id for h in hits}
        linked, used = await self._links_of(hits)
        if self.concepts is not None and rewrite.concepts:
            linked += [
                Link(pid, "concept", cid)
                for cid in rewrite.concepts
                for pid in self.concepts.passages_of((cid,))
            ]
        extra: list[Hit] = []
        for link in linked:
            if link.passage_id in have or link.passage_id not in allowed:
                continue  # already shown, or outside the question's source set
            have.add(link.passage_id)
            extra.append(
                replace(
                    self._hit(link.passage_id, found_by=("graph",)),
                    linked_from=link.via,
                    relation=link.relation,
                )
            )
            if len(extra) == limit:
                break
        return [*hits, *extra], used

    async def _links_of(self, hits: list[Hit]) -> tuple[list[Link], str]:
        ids = [h.passage.id for h in hits]
        hops = self.config.max_hops
        if self.links is self.memory_links:
            return await self.memory_links.neighbours(ids, hops), "memory"
        try:
            async with asyncio.timeout(float(self.config.graph_query_timeout_seconds)):
                return await self.links.neighbours(ids, hops), self.links.name
        except Exception as exc:
            log.warning("links from %s failed: %s", self.links.name, type(exc).__name__)
            reason = "timeout" if isinstance(exc, TimeoutError) else "service_error"
            return await self.memory_links.neighbours(ids, hops), f"memory:{reason}"

    def _retrieval(
        self,
        hits: list[Hit],
        reason: str | None,
        rewrite: Rewrite | None = None,
        links_used: str | None = None,
    ) -> Retrieval:
        hybrid = reason is None
        record = SearchRecord(
            mode="hybrid" if hybrid else "keyword_only",
            reason=reason,
            model=self.meaning.model if hybrid and self.meaning else None,
            settings_version=self.config.version,
            passages=[
                {
                    "passage_id": h.passage.id,
                    "found_by": list(h.found_by),
                    "score": round(h.score, 4),
                    "similarity": None if h.similarity is None else round(h.similarity, 4),
                    "fused": None if h.fused is None else round(h.fused, 6),
                    **(
                        {"linked_from": h.linked_from, "relation": h.relation} if h.relation else {}
                    ),
                }
                for h in hits
            ],
            concepts=list(rewrite.concepts) if rewrite else [],
            links=links_used,
        )
        return Retrieval(hits, record)


def build_store(directory: Path | None = None, config: RagConfig | None = None) -> RagStore:
    sources, passages = load_all(directory)
    concepts_file = (directory or sources_dir()) / "concepts.yaml"
    concepts = ConceptIndex(load_concepts(concepts_file)) if concepts_file.is_file() else None
    if concepts is not None:
        concepts = _known_only(concepts, passages)
    return RagStore(sources, passages, config, concepts)


@lru_cache
def get_rag_store() -> RagStore:
    return build_store()


def _known_only(concepts: ConceptIndex, passages: dict[str, Passage]) -> ConceptIndex:
    """A store built from another directory may lack passages a concept names; leave those out."""
    file = concepts.file.model_copy(deep=True)
    for c in file.concepts:
        c.passages = [p for p in c.passages if p in passages]
    return ConceptIndex(file)
