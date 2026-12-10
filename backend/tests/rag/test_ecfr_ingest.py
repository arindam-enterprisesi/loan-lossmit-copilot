"""The eCFR ingest: label nesting, splitting, cross references, and the file it writes.

The fixtures are the eCFR XML for 12 CFR 1024.40 and 1024.41 as downloaded for 2026-12-07.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.rag.ingest import ecfr
from app.rag.sources import parse_source, resolve_links

FIXTURES = Path(__file__).parent / "fixtures" / "ecfr"
AS_OF = "2026-12-07"
MAX_WORDS = 400
S41 = ecfr.parse_section((FIXTURES / "s1024.41.xml").read_text(encoding="utf-8"))
S40 = ecfr.parse_section((FIXTURES / "s1024.40.xml").read_text(encoding="utf-8"))
OUT41 = {p.id_suffix: p for p in ecfr.build_passages(S41, MAX_WORDS)}


# ---------- the label ladder ----------


@pytest.mark.parametrize(
    ("stack", "label", "expected"),
    [
        ([], "a", ["a"]),
        (["a"], "1", ["a", "1"]),
        (["a"], "b", ["b"]),
        (["a", "1"], "2", ["a", "2"]),
        (["a", "1"], "i", ["a", "1", "i"]),
        (["a", "1", "i"], "ii", ["a", "1", "ii"]),
        (["a", "1", "i"], "A", ["a", "1", "i", "A"]),
        (["a", "1", "i", "A"], "B", ["a", "1", "i", "B"]),
        (["a", "1", "i", "A"], "1", ["a", "1", "i", "A", "1"]),
        # "(i)" after (h) is the next lettered paragraph, not a roman numeral
        (["h"], "i", ["i"]),
        # "(3)" under (A) continues that list, not the paragraph's own numbering
        (["c", "2", "iv", "A", "1"], "2", ["c", "2", "iv", "A", "2"]),
        (["a"], "z", None),
        ([], "1", None),
    ],
)
def test_a_label_continues_the_deepest_list_or_opens_the_next_level(
    stack: list[str], label: str, expected: list[str] | None
) -> None:
    assert ecfr.place(stack, label) == expected


# ---------- reading a section ----------


def test_a_section_has_its_number_and_title() -> None:
    assert (S41.number, S41.title) == ("1024.41", "Loss mitigation procedures")
    assert (S40.number, S40.title) == ("1024.40", "Continuity of contact")


def test_the_nesting_is_rebuilt_from_the_labels() -> None:
    top = [n.path for n in S41.root.children]
    assert top == [(c,) for c in "abcdefghijk"]
    c = next(n for n in S41.root.children if n.path == ("c",))
    assert [n.path[-1] for n in c.children] == ["1", "2", "3", "4"]


def test_a_heading_comes_from_the_italic_text() -> None:
    assert {p.heading for p in OUT41.values() if p.id_suffix in {"i", "b"}} == {
        "(i) Duplicative requests",
        "(b) Receipt of a loss mitigation application",
    }


def test_text_with_unknown_markup_is_refused() -> None:
    xml = '<DIV8 N="§ 1024.99" TYPE="SECTION"><HEAD>§ 1024.99 X.</HEAD><SCRIPT>x</SCRIPT></DIV8>'
    with pytest.raises(ecfr.IngestError, match="unexpected tags"):
        ecfr.parse_section(xml)


def test_a_section_without_a_heading_is_refused() -> None:
    with pytest.raises(ecfr.IngestError, match="heading"):
        ecfr.parse_section("<DIV8><P>(a) text</P></DIV8>")


# ---------- passages ----------


@pytest.mark.parametrize("section", [S40, S41], ids=["1024.40", "1024.41"])
def test_no_passage_is_longer_than_the_limit_and_no_text_is_lost(section: ecfr.Section) -> None:
    sizes = [len(" ".join(p.texts).split()) for p in ecfr.build_passages(section, MAX_WORDS)]
    assert max(sizes) <= MAX_WORDS
    assert sum(sizes) == section.word_count


def test_the_words_of_every_paragraph_are_in_exactly_one_passage() -> None:
    texts = [t for p in OUT41.values() for t in p.texts]
    assert len(texts) == S41.paragraph_count
    assert len(set(texts)) == len(texts)


def test_a_short_paragraph_is_one_passage_with_the_id_the_rules_cite() -> None:
    assert {"b", "d", "e", "f", "g", "h", "i", "j"} <= set(OUT41)
    assert "5 days" in " ".join(OUT41["b"].texts)  # (b)(2)(i)(B) is inside (b)


def test_a_long_paragraph_is_split_and_the_thirty_day_rule_is_in_its_own_passage() -> None:
    assert "c" not in OUT41  # (c) is over the limit; its parts are the passages
    assert {"c.1", "c.2.i", "c.2.iv", "c.3", "c.4.i", "c.4.ii.A"} <= set(OUT41)
    c1 = " ".join(OUT41["c.1"].texts)
    assert "within 30 days of receiving the complete loss mitigation application" in c1
    assert OUT41["c.1"].heading == "(c)(1) Complete loss mitigation application"


def test_a_split_paragraph_with_no_text_of_its_own_leaves_its_parts_without_a_parent() -> None:
    # (c) and (c)(2) are only headings over their parts, so there is no passage to point at;
    # the shared id prefix (c.*) is what groups them.
    assert OUT41["c.2.ii"].parent is None
    assert OUT41["k.3"].parent is None


# ---------- references ----------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("under paragraph (c)(4)(ii) of this section", [("c", "4", "ii")]),
        ("paragraphs (c), (d), and (g) of this section", [("c",), ("d",), ("g",)]),
        (
            "paragraphs (c)(2)(ii), (iii), and (v) of this section",
            [("c", "2", "ii"), ("c", "2", "iii"), ("c", "2", "v")],
        ),
        ("paragraph (b)(2)(i)(B) of this section must", [("b", "2", "i", "B")]),
        ("under paragraph (c) of 12 CFR 1026.36", []),
        ("see section 1024.35(b)", []),
    ],
)
def test_references_are_read_only_when_they_name_this_section(
    text: str, expected: list[tuple[str, ...]]
) -> None:
    assert ecfr.references_in(text) == expected


def test_a_reference_points_at_the_passage_that_holds_the_paragraph() -> None:
    # (g) says "(c)(1)": the passage for it is c.1. (h) is a single passage.
    assert OUT41["g"].refers_to[:2] == ["c.1", "h"]
    # (b)(2)(i)(B) lives inside the single passage b
    assert "b" in OUT41["c.3"].refers_to
    assert all(r in OUT41 for p in OUT41.values() for r in p.refers_to)
    assert all(r != p.id_suffix for p in OUT41.values() for r in p.refers_to)


# ---------- the file it writes ----------


def test_the_written_source_loads_as_authoritative_with_working_links() -> None:
    text = ecfr.render_source(S41, AS_OF, MAX_WORDS)
    source, passages = parse_source(text)
    assert source.id == "reg-x-1024-41"
    assert source.label == "authoritative"
    assert source.version == f"eCFR, up to date as of {AS_OF}"
    assert source.url and source.url.endswith("section-1024.41")
    assert {p.section for p in passages} == set(OUT41)
    by_id = resolve_links({p.id: p for p in passages})
    assert by_id["reg-x-1024-41.g"].refers_to == ("reg-x-1024-41.c.1", "reg-x-1024-41.h")
    assert by_id["reg-x-1024-41.b"].topics == ("regx.receipt",)
    assert by_id["reg-x-1024-41.b"].verified_on == AS_OF


def test_a_section_other_than_41_takes_one_topic_for_all_its_passages() -> None:
    _, passages = parse_source(ecfr.render_source(S40, AS_OF, MAX_WORDS))
    assert {p.topics for p in passages} == {("regx.continuity_of_contact",)}


def test_a_bad_section_number_or_date_is_refused_before_any_request() -> None:
    with pytest.raises(ecfr.IngestError, match="not a section number"):
        ecfr.fetch_section("1024.41/../x", AS_OF)
    with pytest.raises(ValueError, match="Invalid isoformat"):
        ecfr.fetch_section("1024.41", "yesterday")
