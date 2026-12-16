"""Reciprocal rank fusion of the keyword and meaning rankings (research R4). Pure code."""

import pytest

from app.rag.hybrid import Fused, fuse


def run(
    sections: list[str],
    keywords: list[str],
    meanings: list[tuple[str, float]],
    *,
    k: int = 6,
    keyword_weight: float = 1.0,
    meaning_weight: float = 1.0,
) -> list[Fused]:
    return fuse(
        sections,
        keywords,
        meanings,
        k=k,
        rrf_k=60,
        keyword_weight=keyword_weight,
        meaning_weight=meaning_weight,
    )


def ids(found: list[Fused]) -> list[str]:
    return [f.passage_id for f in found]


def test_a_passage_in_both_rankings_appears_once_and_adds_both_ranks() -> None:
    found = run([], ["a", "b"], [("b", 0.5), ("c", 0.4)])
    assert ids(found) == ["b", "a", "c"]
    b, a, c = found
    assert b.fused == pytest.approx(1 / 62 + 1 / 61)
    assert a.fused == pytest.approx(1 / 61)
    assert c.fused == pytest.approx(1 / 62)
    assert (b.found_by, a.found_by, c.found_by) == (("words", "meaning"), ("words",), ("meaning",))
    assert (b.similarity, a.similarity, c.similarity) == (0.5, None, 0.4)


def test_weights_scale_each_ranking() -> None:
    found = run([], ["a"], [("m", 0.9)], keyword_weight=1.0, meaning_weight=3.0)
    assert ids(found) == ["m", "a"]
    assert found[0].fused == pytest.approx(3 / 61)


def test_named_sections_come_first_in_their_order() -> None:
    found = run(["s2", "s1"], ["a", "s1"], [("m", 0.9)])
    assert ids(found)[:2] == ["s2", "s1"]
    assert found[0].found_by == ("section",)
    assert found[1].found_by == ("section", "words")
    assert found[0].fused == 0 and found[1].fused == pytest.approx(1 / 62)


def test_every_keyword_hit_is_kept_and_meaning_fills_only_what_is_left() -> None:
    meanings = [(f"m{i}", 0.9 - i / 100) for i in range(6)]
    found = run([], ["a", "b", "c", "d"], meanings, k=6)
    assert {"a", "b", "c", "d"} <= set(ids(found))
    assert {i for i in ids(found) if i.startswith("m")} == {"m0", "m1"}
    full = run([], ["a", "b", "c"], meanings, k=3, meaning_weight=100.0)
    assert set(ids(full)) == {"a", "b", "c"}


def test_keyword_hits_beyond_k_are_cut_as_keyword_search_cuts_them() -> None:
    assert ids(run(["s"], ["a", "b", "c"], [], k=3)) == ["s", "a", "b"]


def test_ties_are_broken_by_passage_id() -> None:
    assert ids(run([], ["b"], [("a", 0.5)])) == ["a", "b"]


def test_nothing_in_gives_nothing_out() -> None:
    assert run([], [], []) == []
