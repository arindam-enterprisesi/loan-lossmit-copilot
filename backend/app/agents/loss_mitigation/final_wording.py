"""The last check on a loss mitigation report before it is saved (CLAUDE.md rule 3).

Each agent's text is checked where it is written, but a report also stores text those checks never
see, such as the Supervisor's questions and the record of what was removed. So everything is read
once more, whatever field holds it: a sentence with decision wording is taken out, and so is one
suggesting that a recorded value or a status be changed (only a person may weigh that), one
speaking of an override on a case where nobody made one, and one calling expenses documented.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from app.agents.common.guardrails import blocked_words

DECISION_WORDING = "decision wording"
CHANGE_SUGGESTION = "suggests changing a recorded value"
# The reasons and problems below are stored with a report, so none may match a rule it names.
UNRECORDED_OVERRIDE = "mentions a change nobody made"
EXPENSES_DOCUMENTED = "calls expenses documented"
_OVERRIDE = re.compile(r"\boverr(?:id|ode)", re.IGNORECASE)
WITHHELD = "not available"
_SENTENCE = re.compile(r"(?<=[.!?])\s+")

Reason = Callable[[str], str | None]


def suggests_change(text: str, patterns: Sequence[str]) -> bool:
    """Whether ``text`` matches one of the configured change suggestions."""
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


@dataclass(frozen=True)
class CaseWording:
    """What a sentence about one case may not say, beyond decision wording."""

    change_suggestions: Sequence[str]
    documented_expenses: Sequence[str] = ()
    nothing_overridden: bool = False  # nobody has replaced a result or a value on this case

    def problems(self, sentence: str) -> list[tuple[str, str]]:
        """``(kind, problem)`` for each rule the sentence breaks."""
        found: list[tuple[str, str]] = []
        if suggests_change(sentence, self.change_suggestions):
            found.append(
                (
                    CHANGE_SUGGESTION,
                    "suggests that a recorded value be changed; ask only what the file shows",
                )
            )
        if self.nothing_overridden and _OVERRIDE.search(sentence):
            found.append(
                (
                    UNRECORDED_OVERRIDE,
                    "nothing on this case was changed by a person, so say nothing about that",
                )
            )
        if suggests_change(sentence, self.documented_expenses):
            found.append(
                (
                    EXPENSES_DOCUMENTED,
                    "expenses are stated by the borrower or observed in bank statements",
                )
            )
        return found


def tidy_lines(lines: Sequence[str]) -> list[str]:
    """The lines without repeats (case and punctuation aside), each starting with a capital."""
    seen: set[str] = set()
    tidy: list[str] = []
    for line in lines:
        text = line.strip()
        key = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
        if not key or key in seen:
            continue
        seen.add(key)
        tidy.append(text[0].upper() + text[1:])
    return tidy


def why_withheld(extra_words: Iterable[str], wording: CaseWording) -> Reason:
    """Why a sentence may not be in a report, or ``None`` if it may."""
    extra = list(extra_words)

    def reason(sentence: str) -> str | None:
        if blocked_words(sentence, extra):
            return DECISION_WORDING
        found = wording.problems(sentence)
        return found[0][0] if found else None

    return reason


def withhold(value: Any, reason: Reason, path: str = "") -> tuple[Any, list[dict[str, str]]]:
    """``value`` without the sentences ``reason`` names, and where each came from. The removed
    words are not kept: keeping them would put them back in the report. A list entry left empty is
    dropped; any other field left empty says "not available"."""
    removed: list[dict[str, str]] = []

    def clean(found: Any, where: str) -> Any:
        if isinstance(found, str):
            kept: list[str] = []
            reasons: list[str] = []
            for sentence in _SENTENCE.split(found):
                why = reason(sentence)
                if why is None:
                    kept.append(sentence)
                else:
                    reasons.append(why)
            if not reasons:
                return found
            removed.extend(
                {"where": where, "reason": r, "text": ""} for r in dict.fromkeys(reasons)
            )
            return " ".join(kept) or WITHHELD
        if isinstance(found, dict):
            return {k: clean(v, f"{where}.{k}" if where else str(k)) for k, v in found.items()}
        if isinstance(found, list):
            out = []
            for index, item in enumerate(found):
                cleaned = clean(item, f"{where}[{index}]")
                if not (isinstance(item, str) and cleaned == WITHHELD and item != WITHHELD):
                    out.append(cleaned)
            return out
        return found

    return clean(value, path), removed
