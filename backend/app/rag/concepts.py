"""Concepts and aliases (``data/sources/concepts.yaml``): put a question in the corpus's words.

``rewrite`` replaces an alias ("DTI") by its concept's phrase ("debt-to-income ratio") and says
which concepts it matched. The replacement is a substitution, not an addition, so a question keeps
its length and the coverage cut-off is not thrown off. Plain string work: no model and no Neo4j.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.rag.sources import sources_dir


class Concept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    phrase: str
    aliases: list[str] = Field(default_factory=list)
    broader: str | None = None
    passages: list[str] = Field(default_factory=list)


class ConceptsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    concepts: list[Concept]


@dataclass(frozen=True)
class Rewrite:
    question: str  # the question to search
    concepts: tuple[str, ...] = ()  # concept IDs the question matched, in order
    replaced: tuple[tuple[str, str], ...] = ()  # (alias as written, phrase)

    @property
    def changed(self) -> bool:
        return bool(self.replaced)


def load_concepts(path: Path | None = None) -> ConceptsFile:
    target = path or sources_dir() / "concepts.yaml"
    return ConceptsFile.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))


class ConceptIndex:
    def __init__(self, file: ConceptsFile) -> None:
        self.file = file
        self.by_id = {c.id: c for c in file.concepts}
        pairs = sorted(
            ((a, c) for c in file.concepts for a in c.aliases), key=lambda ac: -len(ac[0])
        )  # the longest alias first, so "OT pay" is read before "OT"
        self._alias = {a.lower(): c for a, c in pairs}
        words = "|".join(re.escape(a) for a, _ in pairs)
        self._pattern = (
            re.compile(rf"(?<![\w-])(?:{words})(?![\w-])", re.IGNORECASE) if words else None
        )

    def rewrite(self, question: str) -> Rewrite:
        if self._pattern is None:
            return Rewrite(question)
        replaced: list[tuple[str, str]] = []
        matched: list[str] = []

        def one(m: re.Match[str]) -> str:
            concept = self._alias[m.group(0).lower()]
            if concept.id not in matched:
                matched.append(concept.id)
            replaced.append((m.group(0), concept.phrase))
            return concept.phrase

        text = self._pattern.sub(one, question)
        return Rewrite(text, tuple(matched), tuple(replaced))

    def passages_of(self, concept_ids: tuple[str, ...]) -> list[str]:
        """Passages of the concepts, of the wider concepts above them and of the narrower ones below
        them, in that order of closeness (the concept itself first)."""
        wanted = list(concept_ids)
        wanted += [b for cid in concept_ids if (b := self.by_id[cid].broader) and b not in wanted]
        wanted += [  # one level of nesting is all the file has
            c.id for c in self.file.concepts if c.broader in concept_ids and c.id not in wanted
        ]
        found: list[str] = []
        for cid in wanted:
            found += [p for p in self.by_id[cid].passages if p not in found]
        return found


@lru_cache
def get_concepts() -> ConceptIndex:
    return ConceptIndex(load_concepts())
