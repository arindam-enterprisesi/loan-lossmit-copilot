"""The checks only a loss mitigation draft gets, in code (FR-027, research R10 and R11).

They run beside the checks every report gets (``app.agents.common.guardrails``): a sentence may
not say conditions are met for an option the rules did not mark met, nor that the rules did not
reach an option they checked; nothing may break the case's wording rules (``CaseWording``); a
figure that exists only in a what-if scenario must sit in a sentence that says hypothetical; and a
passage, section, evidence ref or finding it names must be one read or stored in this run.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.agents.common.guardrails import Issue, iter_texts
from app.agents.loss_mitigation.final_wording import CaseWording
from app.agents.tools.lm import not_reached_claims, option_claims
from app.llm.checks import numbers_in
from app.services.lm_pipeline_config import OptionClaims

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_SECTION = re.compile(r"\b(\d{4})\.(\d+)\(([a-z])\)")  # "1024.41(b)"
_REF = re.compile(r"\b(?:hardship|lm_recommendation|checklist|what_if)(?:\.[a-z0-9_]+)+")
_FINDING = re.compile(r"\bF\d+\b")
_REASON = re.compile(r"^option_reasons\[(\d+)\]\.(\w+)$")


@dataclass(frozen=True)
class LmCheck:
    statuses: Mapping[str, str]  # option -> the status that counts, as the rules and people left it
    claims: OptionClaims
    label: str  # the word that marks a what-if figure
    scenario_only: frozenset[Decimal]  # figures no stored result holds
    retrieved: frozenset[str]  # passages read in this run
    sources: frozenset[str]  # guideline source IDs, to recognise a passage ID in text
    known_refs: frozenset[str]
    known_findings: frozenset[str]
    wording: CaseWording | None = None  # what a sentence about this case may not say

    def _unresolved_citations(self, sentence: str) -> list[str]:
        named = [f"reg-x-{part}-{sub}.{letter}" for part, sub, letter in _SECTION.findall(sentence)]
        for source in self.sources:
            named += re.findall(rf"\b{re.escape(source)}(?:\.[a-z0-9-]+)+", sentence)
        # A long Regulation X paragraph is stored as parts (c.1, c.2.i ...): reading any part of
        # "1024.41(c)" is reading that section, so a named id also matches the ids under it.
        return [p for p in dict.fromkeys(named) if not self._was_read(p)]

    def _was_read(self, passage_id: str) -> bool:
        return any(r == passage_id or r.startswith(f"{passage_id}.") for r in self.retrieved)

    def _unresolved_refs(self, sentence: str) -> list[str]:
        unknown = [r for r in _REF.findall(sentence) if r not in self.known_refs]
        unknown += [f for f in _FINDING.findall(sentence) if f not in self.known_findings]
        return list(dict.fromkeys(unknown))

    def problems(self, sentence: str, option: str | None = None) -> list[tuple[str, str]]:
        """``(kind, problem)`` for one sentence. ``option`` is the one an option reason is about."""
        found: list[tuple[str, str]] = []
        if self.wording is not None:
            found += self.wording.problems(sentence)
        for claim in option_claims(sentence, self.statuses, self.claims, option):
            found.append(
                (
                    "unsupported option claim",
                    "says conditions are met for " + ", ".join(claim.options),
                )
            )
        for claim in not_reached_claims(sentence, self.statuses, self.claims, self.label, option):
            found.append(
                (
                    "wrong option status",
                    "says not reached of an option the rules checked: " + ", ".join(claim.options),
                )
            )
        if numbers_in(sentence) & self.scenario_only and self.label not in sentence.lower():
            found.append(
                (
                    "unlabelled hypothetical figure",
                    f"uses a what-if figure without saying {self.label}",
                )
            )
        if cited := self._unresolved_citations(sentence):
            found.append(("unresolved citation", "cites what was not read: " + ", ".join(cited)))
        if refs := self._unresolved_refs(sentence):
            found.append(("unresolved evidence", "unknown refs: " + ", ".join(refs)))
        return found

    def issues(self, draft: dict[str, Any]) -> list[Issue]:
        issues: list[Issue] = []
        for where, text in iter_texts(draft):
            reason = _REASON.match(where)
            if reason and reason[2] == "option":
                continue  # the option's name, not wording
            option = draft["option_reasons"][int(reason[1])]["option"] if reason else None
            found: dict[str, str] = {}
            for sentence in _SENTENCE.split(text):
                for kind, problem in self.problems(sentence, option):
                    found.setdefault(kind, problem)
            issues += [{"where": where, "kind": k, "problem": p} for k, p in found.items()]
        return issues

    def fails(self, sentence: str) -> bool:
        return bool(self.problems(sentence))
