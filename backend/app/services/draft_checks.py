"""The checks every case communication gets, in code, before and after a person edits it
(Feature Design 9.5, research R14, FR-040 and FR-041). Pure: no database and no model.

Fixed text must be unchanged. A free section must be written, may hold no decision wording and no
promise, only figures and dates that match a fact code put into the draft, and no more than its
length limit. In a borrower-facing draft no section may hold an internal-only field, and a free
section may name no option and speak of no what-if. These are wording checks: an unusual paraphrase
can pass them, so a person still reviews every draft before its release is recorded.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.db.enums import DraftSectionKind
from app.llm.checks import check_figures, decision_words, numbers_in
from app.services.draft_templates import CommunicationsConfig, DraftTemplate, text_hash

DECISION_WORDING = "decision_wording"
PROMISE = "promise"
UNMATCHED_FIGURE = "unmatched_figure"
UNMATCHED_DATE = "unmatched_date"
CHANGED_FIXED_TEXT = "changed_fixed_text"
INTERNAL_ONLY = "internal_only"
OPTION_NAMED = "option_named"
HYPOTHETICAL = "hypothetical"
TOO_LONG = "too_long"
NOT_WRITTEN = "not_written"

# What a free section reads when nobody has written it.
UNWRITTEN_TEXT = "not available"

_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_MONTH = "|".join(_MONTHS)
# Longest forms first, so "14 October 2026" is one date and not "October 2026".
_DATE = re.compile(
    rf"\b(?:(?P<iy>\d{{4}})-(?P<im>\d{{2}})(?:-(?P<id>\d{{2}}))?"
    rf"|(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m1>{_MONTH})(?:,?\s+(?P<y1>\d{{4}}))?"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y2>\d{{4}}))?(?![\d,.]\d)"
    rf"|(?P<m3>{_MONTH})\s+(?P<y3>\d{{4}}))\b",
    re.IGNORECASE,
)

Date = tuple[int | None, int, int | None]  # year, month, day


@dataclass(frozen=True)
class DraftCheck:
    section: str
    check: str
    detail: str

    def as_json(self, *, regenerated: bool = False, flagged: bool = True) -> dict[str, Any]:
        return {
            "section": self.section,
            "check": self.check,
            "detail": self.detail,
            "regenerated": regenerated,
            "flagged": flagged,
        }


def _date_of(m: re.Match[str]) -> Date:
    g = m.groupdict()
    if g["iy"]:
        return int(g["iy"]), int(g["im"]), int(g["id"]) if g["id"] else None
    name = g["m1"] or g["m2"] or g["m3"]
    year = g["y1"] or g["y2"] or g["y3"]
    day = g["d1"] or g["d2"]
    return (
        int(year) if year else None,
        _MONTHS.index(name.lower()) + 1,
        int(day) if day else None,
    )


def dates_in(text: str) -> list[tuple[str, Date]]:
    return [(m[0], _date_of(m)) for m in _DATE.finditer(text)]


def _held(date: Date, known: Iterable[Date]) -> bool:
    """A date is held when a fact's date says everything it says (a month may repeat a day's)."""
    return any(all(a is None or a == b for a, b in zip(date, fact, strict=True)) for fact in known)


def _phrases(text: str, phrases: Iterable[str]) -> list[str]:
    lowered = " ".join(text.lower().split())
    return [p for p in phrases if re.search(rf"\b{re.escape(p.lower())}\b", lowered)]


def _wording(
    text: str, config: CommunicationsConfig, extra_words: Iterable[str]
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    words = decision_words(text) + _phrases(text, extra_words)
    if words:
        found.append((DECISION_WORDING, ", ".join(dict.fromkeys(words))))
    if promises := _phrases(text, config.promise_phrases):
        found.append((PROMISE, ", ".join(promises)))
    return found


def _internal(text: str, config: CommunicationsConfig) -> list[str]:
    return list(
        dict.fromkeys(
            m[0]
            for pattern in config.internal_only_patterns
            for m in re.finditer(pattern, text, re.IGNORECASE)
        )
    )


@dataclass(frozen=True)
class DraftRules:
    """What a draft is checked against."""

    template: DraftTemplate
    config: CommunicationsConfig
    facts: Sequence[Mapping[str, str]]
    extra_words: Sequence[str]  # blocked beside the decision words (``agents.yaml``)
    option_names: Sequence[str]  # how text names an option (``lm_pipeline.yaml``)
    hypothetical_label: str

    def check(self, section: str, text: str) -> list[DraftCheck]:
        """What is wrong with one section's text. An unknown section is a changed template."""
        wanted = self.template.section(section)
        if wanted is None:
            return [DraftCheck(section, CHANGED_FIXED_TEXT, "the template has no such section")]
        if wanted.kind is DraftSectionKind.FIXED:
            if text_hash(text) == text_hash((wanted.text or "").strip()):
                return []
            return [DraftCheck(section, CHANGED_FIXED_TEXT, "fixed text differs from the template")]
        if wanted.kind is DraftSectionKind.FREE and text.strip() in ("", UNWRITTEN_TEXT):
            return [DraftCheck(section, NOT_WRITTEN, "nothing has been written here")]
        found: list[tuple[str, str]] = []
        borrower = self.template.borrower_facing
        if borrower and (internal := _internal(text, self.config)):
            found.append((INTERNAL_ONLY, ", ".join(internal)))
        if wanted.kind is DraftSectionKind.FREE:
            found += _wording(text, self.config, self.extra_words)
            found += self._facts(text)
            if borrower:
                if named := _phrases(text, self.option_names):
                    found.append((OPTION_NAMED, ", ".join(named)))
                if _phrases(text, [self.hypothetical_label]):
                    found.append((HYPOTHETICAL, "speaks of a what-if scenario"))
            limit = wanted.max_chars or 0
            if len(text) > limit:
                found.append((TOO_LONG, f"{len(text)} characters; the limit is {limit}"))
        return [DraftCheck(section, check, detail) for check, detail in found]

    def _facts(self, text: str) -> list[tuple[str, str]]:
        stated = " \n".join(f"{f['value']} \n{f.get('working', '')}" for f in self.facts)
        known = [d for _, d in dates_in(stated)]
        found: list[tuple[str, str]] = []
        unknown = [written for written, date in dates_in(text) if not _held(date, known)]
        if unknown:
            found.append((UNMATCHED_DATE, ", ".join(dict.fromkeys(unknown))))
        # A date's digits are judged as a date, not again as figures.
        if figures := check_figures(_DATE.sub(" ", text), numbers_in(stated)):
            found.append((UNMATCHED_FIGURE, ", ".join(figures)))
        return found

    def check_all(self, sections: Sequence[Mapping[str, Any]]) -> list[DraftCheck]:
        checks = [c for s in sections for c in self.check(str(s["id"]), str(s["text"]))]
        held = {str(s["id"]) for s in sections}
        checks += [
            DraftCheck(s.id, CHANGED_FIXED_TEXT, "a fixed section is missing")
            for s in self.template.sections
            if s.kind is DraftSectionKind.FIXED and s.id not in held
        ]
        return checks
