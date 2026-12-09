"""Combining the keyword and meaning rankings by reciprocal rank fusion (research R4 of
specs/001-hybrid-guideline-search).

Pure code on passage IDs: no I/O and no model. A passage's fused score is the sum, over the
rankings it is in, of ``weight / (rrf_k + rank)``. Passages named by section come first, and every
passage keyword search alone would return is kept; passages found only by meaning fill the places
left up to ``k``. The scores are search relevance, not money or a ratio about a borrower, so they
are floats.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Fused:
    passage_id: str
    found_by: tuple[str, ...]  # "section", "words", "meaning"
    fused: float
    similarity: float | None


def fuse(
    sections: Sequence[str],
    keywords: Sequence[str],
    meanings: Sequence[tuple[str, float]],
    *,
    k: int,
    rrf_k: int,
    keyword_weight: float,
    meaning_weight: float,
) -> list[Fused]:
    """``sections`` are the passages the question names; ``keywords`` and ``meanings`` are the two
    rankings, best first, each holding only passages that passed its own cut-off."""
    named = list(dict.fromkeys(sections))
    keyword_rank = {pid: n for n, pid in enumerate(keywords, start=1)}
    meaning_rank = {pid: n for n, (pid, _) in enumerate(meanings, start=1)}
    similarity = dict(meanings)

    def entry(pid: str) -> Fused:
        found_by: list[str] = []
        score = 0.0
        if pid in named:
            found_by.append("section")
        if pid in keyword_rank:
            found_by.append("words")
            score += keyword_weight / (rrf_k + keyword_rank[pid])
        if pid in meaning_rank:
            found_by.append("meaning")
            score += meaning_weight / (rrf_k + meaning_rank[pid])
        return Fused(pid, tuple(found_by), score, similarity.get(pid))

    def best_first(found: Fused) -> tuple[float, str]:
        return -found.fused, found.passage_id

    # What keyword search alone returns: never pushed out by a meaning match.
    kept = (named + [pid for pid in keywords if pid not in named])[:k]
    first = named[:k]
    extra = sorted(
        (entry(pid) for pid, _ in meanings if pid not in {*kept, *named}), key=best_first
    )
    rest = [entry(pid) for pid in kept[len(first) :]] + extra[: k - len(kept)]
    return [entry(pid) for pid in first] + sorted(rest, key=best_first)
