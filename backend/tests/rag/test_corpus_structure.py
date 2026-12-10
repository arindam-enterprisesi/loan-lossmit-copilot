"""Passage metadata, the corpus linter and the coverage report (guideline graph plan, A1)."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.rag.lint import (
    EXEMPT,
    TOPICS_PATH,
    TopicsConfig,
    coverage,
    coverage_errors,
    get_topics,
    lint,
    load_topics,
    main,
)
from app.rag.sources import (
    Passage,
    Source,
    SourceError,
    links_of,
    load_all,
    parse_source,
    resolve_links,
)

FRONT = "---\nid: s\ntitle: S\nkind: agency_guide\nlabel: illustrative\n---\n"
SOURCES, PASSAGES = load_all()
CFG = get_topics()


def passage(pid: str, **extra: Any) -> Passage:
    source_id, _, section = pid.partition(".")
    return Passage(pid, source_id, section, "heading", extra.pop("text", "some text"), **extra)


def source(sid: str = "s", **extra: Any) -> Source:
    fields: dict[str, Any] = {
        "id": sid,
        "title": "S",
        "kind": "agency_guide",
        "label": "illustrative",
        "version": None,
        "publisher": None,
        "url": None,
        "notice": None,
    }
    return Source(**{**fields, **extra})


# ---------- reading the metadata comment ----------


def test_a_passage_without_a_comment_loads_as_before() -> None:
    _, found = parse_source(FRONT + "## a | A\ntext one\n")
    assert found[0].text == "text one"
    assert found[0].parent is None and found[0].topics == () and found[0].overrides == ()


def test_the_metadata_comment_is_read_and_left_out_of_the_text() -> None:
    body = (
        "## a | A\n"
        "<!-- topics: uw.dti, uw.debts; overrides: s.b, t.c; parent: z; effective: 2025-08-13;"
        " verified_on: 2026-12-01 -->\n\n"
        "text   one\n"
    )
    _, found = parse_source(FRONT + body)
    p = found[0]
    assert p.text == "text one"
    assert p.topics == ("uw.dti", "uw.debts")
    assert p.overrides == ("s.b", "t.c")
    assert p.parent == "z"
    assert p.effective_from == "2025-08-13" and p.verified_on == "2026-12-01"


def test_unknown_or_repeated_metadata_is_refused() -> None:
    with pytest.raises(SourceError, match="unknown metadata 'colour'"):
        parse_source(FRONT + "## a | A\n<!-- colour: red -->\ntext\n")
    with pytest.raises(SourceError, match="given twice"):
        parse_source(FRONT + "## a | A\n<!-- topics: x; topics: y -->\ntext\n")
    with pytest.raises(SourceError, match="is empty"):
        parse_source(FRONT + "## a | A\n<!-- topics: x -->\n")


def test_a_comment_further_down_is_ordinary_text() -> None:
    _, found = parse_source(FRONT + "## a | A\ntext <!-- topics: x --> more\n")
    assert "<!--" in found[0].text and found[0].topics == ()


# ---------- resolving links ----------


def test_links_are_made_full_ids_and_unknown_ones_are_kept() -> None:
    passages = {
        "s.a": passage("s.a"),
        "s.a.1": passage("s.a.1", parent="a", refers_to=("s.a", "nowhere.x"), overrides=("t.b",)),
        "t.b": passage("t.b"),
    }
    out = resolve_links(passages)
    child = out["s.a.1"]
    assert child.parent == "s.a"  # a section of its own source
    assert child.refers_to == ("s.a", "nowhere.x")  # a dangling link is kept for the linter
    assert child.overrides == ("t.b",)
    assert links_of(child)["parent"] == ("s.a",)


# ---------- the loaded corpus ----------


def test_the_overlay_records_what_it_overrides() -> None:
    lo1 = PASSAGES["lender-overlay.LO-1"]
    assert set(lo1.overrides) == {"fnma-sg.B3-3.1-01.variable", "fhlmc-guide.5303.1"}
    assert PASSAGES["lender-overlay.LO-2"].implements == ("fnma-sg.B3-6-02",)
    assert PASSAGES["reg-x-1024-41.g"].refers_to == ("reg-x-1024-41.c.1", "reg-x-1024-41.h")
    assert PASSAGES["fnma-sg.B3-3.1-01.variable"].parent == "fnma-sg.B3-3.1-01"


def test_the_seeded_sample_investor_passages_carry_topics() -> None:
    assert PASSAGES["sample-investor-a-v1.payment-deferral.3"].topics == ("lm.payment_deferral",)


def test_the_corpus_has_no_lint_errors() -> None:
    errors = [i for i in lint(SOURCES, PASSAGES, CFG) if i.level == "error"]
    assert errors == []
    assert coverage_errors(CFG) == []
    assert main([]) == 0


# ---------- the linter ----------


def messages(
    passages: dict[str, Passage], sources: dict[str, Source] | None = None, **kw: Any
) -> list[str]:
    srcs = sources or {"s": source()}
    return [str(i) for i in lint(srcs, passages, CFG, today=date(2026, 12, 9), **kw)]


def test_a_link_to_nothing_or_to_itself_is_an_error() -> None:
    out = messages({"s.a": passage("s.a", overrides=("s.gone",), refers_to=("s.a",))})
    assert any("overrides links to 's.gone'" in m for m in out)
    assert any("refers_to links to itself" in m for m in out)


def test_a_parent_chain_that_loops_is_an_error() -> None:
    out = messages({"s.a": passage("s.a", parent="s.b"), "s.b": passage("s.b", parent="s.a")})
    assert sum("loops back" in m for m in out) == 2


def test_an_unknown_topic_and_a_bad_date_are_errors() -> None:
    out = messages(
        {"s.a": passage("s.a", topics=("uw.dti", "uw.dit"), effective_from="13/08/2025")}
    )
    assert any("topic 'uw.dit' is not in rag_topics.yaml" in m for m in out)
    assert not any("uw.dti'" in m for m in out)
    assert any("effective '13/08/2025' is not an ISO date" in m for m in out)


def test_an_authoritative_source_needs_a_url_and_a_version() -> None:
    out = messages({"s.a": passage("s.a")}, {"s": source(label="authoritative")})
    assert any("needs a url" in m for m in out) and any("needs a version" in m for m in out)
    ok = messages(
        {"s.a": passage("s.a")},
        {"s": source(label="authoritative", url="https://x", version="eCFR as of 2026-12-09")},
    )
    assert not any("authoritative" in m for m in ok)


def test_a_long_or_stale_passage_is_a_warning_not_an_error() -> None:
    words = " ".join(["word"] * (CFG.max_passage_words + 1))
    out = messages({"s.a": passage("s.a", text=words, verified_on="2024-01-01")})
    assert any(m.startswith("WARNING") and "split it" in m for m in out)
    assert any(m.startswith("WARNING") and "last verified 2024-01-01" in m for m in out)
    assert not any(m.startswith("ERROR") for m in out)


def test_errors_are_listed_before_warnings() -> None:
    long_text = " ".join(["word"] * (CFG.max_passage_words + 1))
    out = messages({"s.a": passage("s.a", text=long_text, overrides=("s.gone",))})
    assert out[0].startswith("ERROR") and out[-1].startswith("WARNING")


# ---------- the coverage report ----------


def test_coverage_marks_covered_holes_and_exempt_items() -> None:
    report = {(i.kind, i.key): i for i in coverage(PASSAGES, CFG)}
    assert report[("flag", "AL-W106")].status == "covered"  # DTI has passages
    assert "lender-overlay.LO-2" in report[("flag", "AL-W106")].found
    assert report[("flag", "CR-W101")].status == "covered"  # B3-5.3-05, credit utilization
    assert report[("checklist", "tax_returns_two_years")].status == "covered"  # B1-1-03
    # No page read on 2026-12-10 said anything about these, so they stay holes, not invented text.
    holes = {k for (kind, k), i in report.items() if i.status == "hole"}
    assert holes == {"AL-W102", "CR-W105", "HB-W101"}
    assert report[("flag", "DI-CHK-01")].status == "exempt"
    assert report[("condition", "payment_deferral.months_delinquent")].status == "covered"
    assert report[("timing", "acknowledge_application")].wants == "reg-x-1024-41.b"


def test_every_flag_and_checklist_item_is_listed_in_covers() -> None:
    """A new flag code or checklist item must say what it covers (or that it is exempt)."""
    assert [i for i in coverage(PASSAGES, CFG) if i.status == "unmapped"] == []


def test_a_citation_to_a_missing_passage_is_a_hole() -> None:
    without = {pid: p for pid, p in PASSAGES.items() if pid != "reg-x-1024-41.b"}
    report = {(i.kind, i.key): i for i in coverage(without, CFG)}
    assert report[("timing", "acknowledge_application")].status == "hole"


# ---------- the settings file ----------


def test_the_topics_file_is_versioned_labelled_and_consistent() -> None:
    assert CFG.label == "illustrative" and CFG.version
    assert len(CFG.topics) == len(set(CFG.topics))
    topics = set(CFG.topics)
    used = {t for p in PASSAGES.values() for t in p.topics}
    assert used <= topics
    assert {
        t for t in [*CFG.covers.flags.values(), *CFG.covers.checklist.values()] if t != EXEMPT
    } <= topics


@pytest.mark.parametrize(
    ("key", "value"), [("max_passage_words", 5), ("verified_within_days", 0), ("label", "maybe")]
)
def test_a_bad_topics_value_is_refused(tmp_path: Path, key: str, value: Any) -> None:
    raw = yaml.safe_load(TOPICS_PATH.read_text(encoding="utf-8"))
    raw[key] = value
    path = tmp_path / "rag_topics.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError, match=key):
        load_topics(path)
    assert isinstance(CFG, TopicsConfig)
