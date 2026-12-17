"""The code check only the personal loan memo gets: nothing is called verified too early.

Code matching a declared figure to a document is not verification; a person records the employer
and existing exposure checks. While either is open, a statement that says something is verified,
confirmed or corroborated goes back to the Writer, and is removed if it comes back unchanged.
Questions and conditions are requests to the officer, so they are not read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.agents.common.guardrails import iter_texts

STATEMENTS = ("summary", "strengths", "points_to_review")
# The checks behind a claim about employment, income or existing debts.
NEEDED = frozenset({"employer", "existing_exposure"})
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_CLAIM = re.compile(
    r"\b(?:verified|confirmed|corroborated)\b"
    r"(?!\s+(?:net|gross|monthly)\b)"  # "verified net monthly income" is the policy's own term
    r"(?!\s+in the bank (?:account|statement))",  # what the statement does show
    re.IGNORECASE,
)
# Words before a claim that turn it into a denial, a condition or something still to be done.
_NOT_A_CLAIM = re.compile(
    r"(?:\b(?:not|no|never|until|once|whether|if|unless)\b[^.;,]{0,40}"
    r"|\b(?:to be|must be|should be|needs? to be|ha(?:s|ve) to be|will be|can be)"
    r"\s+(?:\w+ly\s+)?)$",
    re.IGNORECASE,
)


def claims_verification(sentence: str) -> bool:
    if sentence.rstrip().endswith("?"):
        return False
    return any(not _NOT_A_CLAIM.search(sentence[: m.start()]) for m in _CLAIM.finditer(sentence))


@dataclass(frozen=True)
class MemoWording:
    """A ``PillarCheck`` (``app.agents.common.draft``)."""

    pending: frozenset[str]  # checks a person has not recorded

    def fails(self, sentence: str) -> bool:
        return bool(self.pending & NEEDED) and claims_verification(sentence)

    def issues(self, draft: dict[str, Any]) -> list[dict[str, str]]:
        return [
            {
                "where": path,
                "kind": "unrecorded check",
                "problem": (
                    "calls something verified, confirmed or corroborated while a person has not "
                    "recorded the check: say what the document shows instead"
                ),
            }
            for path, text in iter_texts({k: draft[k] for k in STATEMENTS if k in draft})
            if any(self.fails(s) for s in _SENTENCE.split(text))
        ]
