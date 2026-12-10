"""The corpus linter and the coverage report (plan: guideline graph, commit A1).

    uv run python -m app.rag.lint                 # check the corpus; exit 1 on any error
    uv run python -m app.rag.lint --coverage      # also list what no passage covers yet

The linter checks the corpus as written: every link names a passage that exists, no passage is its
own ancestor, topics come from ``config/rag_topics.yaml``, dates are dates, an ``authoritative``
source says where its text came from and as of when, and no passage is so long that it should be
split. It reads files and runs in code; no model is involved.

The coverage report answers "what should a person be able to ask the assistant about, and can
they?". Every flag code and checklist item the pipeline can raise names a topic in
``rag_topics.yaml``; the item is covered when a passage carries that topic. Every waterfall
condition and timing rule already cites a passage, so it is covered when that passage exists. An
item with nothing behind it is a hole. The report lists holes; it does not fail the build, because
closing them is the corpus work.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.rag.concepts import ConceptsFile, load_concepts
from app.rag.sources import BACKEND_ROOT, Passage, Source, links_of, load_all, sources_dir

CONFIG_DIR = BACKEND_ROOT / "config"
TOPICS_PATH = CONFIG_DIR / "rag_topics.yaml"
EXEMPT = "exempt"


class Covers(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flags: dict[str, str]
    checklist: dict[str, str]


class TopicsConfig(BaseModel):
    """``config/rag_topics.yaml``: the corpus vocabulary and its limits, versioned and labelled."""

    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    max_passage_words: int = Field(ge=20)
    verified_within_days: int = Field(ge=1)
    topics: list[str]
    covers: Covers


def load_topics(path: Path = TOPICS_PATH) -> TopicsConfig:
    return TopicsConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache
def get_topics() -> TopicsConfig:
    return load_topics()


# ---------- the linter ----------


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warning"]
    where: str  # a source id or a passage id
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper():7} {self.where}: {self.message}"


def _iso(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def lint(
    sources: Mapping[str, Source],
    passages: Mapping[str, Passage],
    cfg: TopicsConfig,
    *,
    today: date | None = None,
) -> list[Issue]:
    """Every problem in the loaded corpus, errors first then warnings, each in a stable order."""
    today = today or date.today()
    known_topics = set(cfg.topics)
    issues: list[Issue] = []

    for sid, source in sorted(sources.items()):
        if source.label == "authoritative":
            if not source.url:
                issues.append(Issue("error", sid, "an authoritative source needs a url"))
            if not source.version:
                issues.append(
                    Issue("error", sid, "an authoritative source needs a version or as-of date")
                )

    for pid, p in sorted(passages.items()):
        for kind, targets in links_of(p).items():
            for target in targets:
                if target == pid:
                    issues.append(Issue("error", pid, f"{kind} links to itself"))
                elif target not in passages:
                    issues.append(
                        Issue("error", pid, f"{kind} links to {target!r}, which is not a passage")
                    )
        for topic in p.topics:
            if topic not in known_topics:
                issues.append(Issue("error", pid, f"topic {topic!r} is not in rag_topics.yaml"))
        for field, value in (("effective", p.effective_from), ("verified_on", p.verified_on)):
            if value is not None and _iso(value) is None:
                issues.append(
                    Issue("error", pid, f"{field} {value!r} is not an ISO date (YYYY-MM-DD)")
                )
        words = len(p.text.split())
        if words > cfg.max_passage_words:
            issues.append(
                Issue(
                    "warning",
                    pid,
                    f"{words} words; split it into child passages (limit {cfg.max_passage_words})",
                )
            )
        checked = _iso(p.verified_on)
        if checked is not None and (today - checked).days > cfg.verified_within_days:
            issues.append(
                Issue(
                    "warning",
                    pid,
                    f"last verified {p.verified_on}; compare it with its source again",
                )
            )
        if _in_cycle(pid, passages):
            issues.append(Issue("error", pid, "its parent chain loops back to itself"))

    issues.sort(key=lambda i: (i.level != "error", i.where, i.message))
    return issues


def _in_cycle(pid: str, passages: Mapping[str, Passage]) -> bool:
    seen = {pid}
    parent = passages[pid].parent
    while parent and parent in passages:
        if parent in seen:
            return True
        seen.add(parent)
        parent = passages[parent].parent
    return False


# ---------- the coverage report ----------


@dataclass(frozen=True)
class CoverageItem:
    kind: Literal["flag", "checklist", "condition", "timing"]
    key: str
    status: Literal["covered", "hole", "unmapped", "exempt"]
    wants: str  # the topic, or the passage a condition or timing rule cites
    found: tuple[str, ...] = ()  # the passages that carry the topic

    @property
    def is_gap(self) -> bool:
        return self.status in ("hole", "unmapped")


def _flag_codes(config_dir: Path) -> list[str]:
    codes: set[str] = set()
    for name in ("thresholds.yaml", "validation.yaml"):
        raw = yaml.safe_load((config_dir / name).read_text(encoding="utf-8")) or {}
        codes.update(str(code).split(":")[0] for code in (raw.get("flags") or {}))
    return sorted(codes)


def _checklist_items(config_dir: Path) -> list[str]:
    raw = yaml.safe_load((config_dir / "checklists.yaml").read_text(encoding="utf-8")) or {}
    items = {
        str(item["id"])
        for checklist in (raw.get("checklists") or {}).values()
        for item in checklist.get("items", [])
    }
    return sorted(items)


def _cited_passages(config_dir: Path) -> list[tuple[Literal["condition", "timing"], str, str]]:
    """(kind, key, passage id) for each waterfall condition and timing rule."""
    found: list[tuple[Literal["condition", "timing"], str, str]] = []
    for path in sorted((config_dir / "rule_sets").glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for option in raw.get("options", []):
            for cond in option.get("conditions", []):
                found.append(("condition", str(cond["id"]), str(cond["passage_id"])))
    raw = yaml.safe_load((config_dir / "timing_rules.yaml").read_text(encoding="utf-8")) or {}
    for rule in raw.get("rules", []):
        found.append(("timing", str(rule["id"]), str(rule["passage_id"])))
    return found


def coverage(
    passages: Mapping[str, Passage], cfg: TopicsConfig, config_dir: Path = CONFIG_DIR
) -> list[CoverageItem]:
    """One entry per flag code, checklist item, waterfall condition and timing rule."""
    by_topic: dict[str, list[str]] = {}
    for pid, p in sorted(passages.items()):
        for topic in p.topics:
            by_topic.setdefault(topic, []).append(pid)

    def by_mapping(
        kind: Literal["flag", "checklist"], keys: Iterable[str], mapping: Mapping[str, str]
    ) -> list[CoverageItem]:
        out: list[CoverageItem] = []
        for key in keys:
            topic = mapping.get(key)
            if topic is None:
                out.append(CoverageItem(kind, key, "unmapped", ""))
            elif topic == EXEMPT:
                out.append(CoverageItem(kind, key, "exempt", ""))
            elif by_topic.get(topic):
                out.append(CoverageItem(kind, key, "covered", topic, tuple(by_topic[topic])))
            else:
                out.append(CoverageItem(kind, key, "hole", topic))
        return out

    items = by_mapping("flag", _flag_codes(config_dir), cfg.covers.flags)
    items += by_mapping("checklist", _checklist_items(config_dir), cfg.covers.checklist)
    for kind, key, passage_id in _cited_passages(config_dir):
        found = (passage_id,) if passage_id in passages else ()
        items.append(CoverageItem(kind, key, "covered" if found else "hole", passage_id, found))
    return items


def coverage_errors(cfg: TopicsConfig) -> list[Issue]:
    """A ``covers`` entry that names a topic the vocabulary lacks."""
    known = set(cfg.topics) | {EXEMPT}
    return [
        Issue("error", f"covers.{group}.{key}", f"topic {topic!r} is not in rag_topics.yaml")
        for group, mapping in (("flags", cfg.covers.flags), ("checklist", cfg.covers.checklist))
        for key, topic in sorted(mapping.items())
        if topic not in known
    ]


# ---------- the command ----------


def _print_coverage(items: list[CoverageItem]) -> None:
    gaps = [i for i in items if i.is_gap]
    counts = {
        s: sum(1 for i in items if i.status == s) for s in ("covered", "hole", "unmapped", "exempt")
    }
    print(
        f"coverage: {counts['covered']} covered, {counts['hole']} holes, "
        f"{counts['unmapped']} unmapped, {counts['exempt']} exempt"
    )
    for item in gaps:
        what = f"wants {item.wants}" if item.wants else "not listed in rag_topics.yaml covers"
        print(f"  {item.status.upper():8} {item.kind} {item.key}: {what}")


def lint_concepts(concepts: ConceptsFile, passages: Mapping[str, Passage]) -> list[Issue]:
    """Every passage and wider concept a concept names exists, and no alias belongs to two."""
    issues: list[Issue] = []
    ids = [c.id for c in concepts.concepts]
    for cid in sorted({i for i in ids if ids.count(i) > 1}):
        issues.append(Issue("error", f"concept {cid}", "defined twice"))
    owner: dict[str, str] = {}
    for c in concepts.concepts:
        where = f"concept {c.id}"
        for pid in c.passages:
            if pid not in passages:
                issues.append(Issue("error", where, f"names a passage that is not loaded: {pid}"))
        if c.broader and c.broader not in set(ids):
            issues.append(Issue("error", where, f"broader concept does not exist: {c.broader}"))
        if c.broader == c.id:
            issues.append(Issue("error", where, "is its own broader concept"))
        for word in [c.phrase, *c.aliases]:
            key = word.lower()
            if key in owner and owner[key] != c.id:
                issues.append(Issue("error", where, f"{word!r} also belongs to {owner[key]}"))
            owner[key] = c.id
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the guideline corpus.")
    parser.add_argument("--coverage", action="store_true", help="also print the coverage report")
    args = parser.parse_args(argv)

    cfg = get_topics()
    sources, passages = load_all()
    issues = lint(sources, passages, cfg) + coverage_errors(cfg)
    concepts_file = sources_dir() / "concepts.yaml"
    if concepts_file.is_file():
        issues += lint_concepts(load_concepts(concepts_file), passages)
    for issue in issues:
        print(issue)
    errors = sum(1 for i in issues if i.level == "error")
    warnings = len(issues) - errors
    print(
        f"{len(passages)} passages in {len(sources)} sources: {errors} errors, {warnings} warnings"
    )
    if args.coverage:
        _print_coverage(coverage(passages, cfg))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
