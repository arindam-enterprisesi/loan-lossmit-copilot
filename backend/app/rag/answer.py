"""The cited answer (Feature Design 5.4 steps 4 to 8): retrieve, call answer@3, check in code.

    answer = await ask("How is overtime income evaluated?", "all")

With no passage above the threshold the answer is "no supporting passage found" and no model is
called. Otherwise the model writes short sentences, each citing passages by marker, and code
then removes every sentence that

* cites nothing, or a marker that was not retrieved;
* quotes text that is not an exact piece of a passage it cites, or quotes more than allowed;
* repeats a number (a period, a date part, an amount) that no passage it cites contains (the name
  of a regulation it cites, such as "12 CFR 1024.41", is not counted as a number);
* uses decision wording (rule 3).

The number of removed sentences is part of the answer, so the screen can say so. If every
sentence is removed, the answer becomes "no supporting passage found".
"""

from __future__ import annotations

import asyncio
import difflib
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.llm.checks import check_figures, decision_words, normalise, numbers_in
from app.llm.gateway import Gateway, get_gateway
from app.llm.routing import (
    LIGHT,
    STANDARD,
    Tier,
    load_routing_config,
    route_question,
    routing_enabled,
)
from app.llm.tasks import clean_text
from app.prompts.schemas.guidelines import GuidelineAnswerResult
from app.rag.links import PHRASES
from app.rag.store import Hit, RagStore, get_rag_store

NO_SUPPORT = "no supporting passage found"
TASK = "guideline_answer"
PROMPT_ID = "answer@3"

_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")
_NAME_MATCH = 0.85  # how alike a word and a name word must be (a typo such as "whitefield")


# Words that ask the system to decide. No guide answers them and the system never states one
# (rule 3), so they cannot help search: in a question they only pull in passages that happen to use
# the word. "qualified" is not here: "qualified written request" is a Regulation X term.
_DECISION_ASKS = re.compile(r"\b(?:eligib(?:le|ility)|qualif(?:y|ies|ying))\b", re.IGNORECASE)


def without_decision_asks(question: str) -> str:
    """``question`` for searching, without "eligible", "qualify" and their forms."""
    return re.sub(r"\s+", " ", _DECISION_ASKS.sub("", question)).strip()


def search_text(question: str, names: Iterable[str] = ()) -> str:
    """What is searched for: the question without borrower names and decision-asking words.

    The model still gets the question as typed."""
    return without_decision_asks(without_names(question, names))


def without_names(question: str, names: Iterable[str]) -> str:
    """``question`` for searching, without the words of the attached case's borrower names.

    A name is in no guide, and search counts a word that no source uses against every passage, so a
    borrower's name in the question would hide every passage. A word is taken out when it is a name
    word or nearly one ("whitefield" for "Whitfield"). The model still gets the question as typed.
    """
    wanted = {n.lower() for name in names for n in _WORD.findall(name) if len(n) >= 3}
    if not wanted:
        return question

    def is_name(word: str) -> bool:
        w = word.lower()
        return len(w) >= 3 and any(
            w == n or difflib.SequenceMatcher(None, w, n).ratio() >= _NAME_MATCH for n in wanted
        )

    kept = _WORD.sub(lambda m: "" if is_name(m.group()) else m.group(), question)
    return re.sub(r"\s+", " ", kept).strip()


@dataclass
class CheckedAnswer:
    """What the endpoint returns (``frontend/src/lib/guidelines-types.ts`` GuidelineAnswer)."""

    id: str
    question: str
    source_set: str
    case_id: str | None
    asked_at: str
    status: str  # "answered" | "no_support"
    sentences: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    comparison: dict[str, Any] | None
    facts_to_check: list[str]
    notice: str | None
    removed_sentences: int
    # Not shown to the reader; kept for the audit record and the evaluation.
    retrieved: list[dict[str, Any]] = field(default_factory=list)
    removed: list[dict[str, Any]] = field(default_factory=list)
    model: dict[str, Any] | None = None
    search: dict[str, Any] | None = None  # how the passages were found (the full search record)

    def public(self) -> dict[str, Any]:
        out = dict(vars(self))
        for key in ("retrieved", "removed", "model", "search"):
            out.pop(key)
        return out


def link_line(hit: Hit, markers: dict[str, int]) -> str:
    """What the system knows about how an added passage relates to the one it was found from."""
    if not hit.relation:
        return ""
    if hit.relation == "concept":
        return f"\nLink: found through the concept {clean_text(hit.linked_from or '')}"
    via = markers.get(hit.linked_from or "")
    if via is None:
        return ""
    return f"\nLink: this passage {PHRASES.get(hit.relation, hit.relation)} [{via}]"


def format_passages(hits: Sequence[Hit]) -> str:
    markers = {hit.passage.id: n for n, hit in enumerate(hits, start=1)}
    blocks = []
    for marker, hit in enumerate(hits, start=1):
        s = hit.source
        blocks.append(
            f"[{marker}] {clean_text(s.title)} | section {clean_text(hit.passage.section)}: "
            f"{clean_text(hit.passage.heading)} | {s.label}"
            + (f" | version {clean_text(s.version)}" if s.version else "")
            + link_line(hit, markers)
            + f"\n{clean_text(hit.passage.text)}"
        )
    return "\n\n".join(blocks)


def passage_out(store: RagStore, hit: Hit) -> dict[str, Any]:
    s = hit.source
    return {
        "id": hit.passage.id,
        "source_id": s.id,
        "source_title": s.title,
        "heading": f"{hit.passage.section} {hit.passage.heading}",
        "text": hit.passage.text,
        "label": s.label,
        "page": hit.passage.page,
        "version": s.version,
        "notice": s.notice,
    }


# A regulation as a source title names it, for example "12 CFR 1024.41".
_REGULATION = re.compile(r"\b(\d+)\s+C\.?F\.?R\.?\s*(?:§\s*)?(\d+\.\d+)")


def _without_regulation_names(text: str, titles: Iterable[str]) -> str:
    """``text`` without the names of the regulations that ``titles`` carry.

    A regulation's number is its name, not a figure about anything, and it is in the source's title
    rather than in a passage's text. Only the name is taken out, so its numbers are not freed for
    other uses: "12 days" is still checked. A bare "1024.41" is also still checked; it counts as the
    name only after the title number and "CFR", "§" or "section", or before a "(b)".
    """
    for title in titles:
        for number, section in _REGULATION.findall(title):
            exact = rf"{re.escape(section)}(?!\d|\.\d)"
            before = rf"(?:(?<![\w.,]){number}\s+C\.?F\.?R\.?\s*(?:§\s*)?|§\s*|\b[Ss]ection\s+)"
            text = re.sub(rf"{before}{exact}|(?<![\w.,$]){exact}(?=\([a-z]\))", " ", text)
    return text


def _check_sentence(
    sentence: Any, hits: Sequence[Hit], max_quote_chars: int
) -> tuple[list[int], str | None]:
    """The sentence's valid markers, or the reason it is removed."""
    markers = list(dict.fromkeys(sentence.citations))
    if not markers:
        return [], "no citation"
    if any(m < 1 or m > len(hits) for m in markers):
        return [], "cites a passage that was not retrieved"
    cited = [hits[m - 1].passage for m in markers]
    # A quotation longer than the limit is dropped and the sentence is kept: the sentence still has
    # its citation and its figures are still checked, and the quotation is not shown. A quotation
    # that is not in the cited passage still removes the sentence.
    if sentence.quote is not None and sentence.quote.strip():
        too_long = len(sentence.quote) > max_quote_chars
        if not too_long and not any(normalise(sentence.quote) in normalise(p.text) for p in cited):
            return [], "quotation is not in the cited passage"
    figures = _without_regulation_names(sentence.text, [hits[m - 1].source.title for m in markers])
    unverified = check_figures(figures, numbers_in(*(f"{p.section} {p.text}" for p in cited)))
    if unverified:
        return [], "a figure is not in the cited passages: " + ", ".join(unverified)
    if decision_words(sentence.text):
        return [], "decision wording"
    return markers, None


async def ask(
    question: str,
    source_set: str = "all",
    *,
    case_id: str | None = None,
    case_facts: Sequence[str] = (),
    case_names: Sequence[str] = (),
    store: RagStore | None = None,
    gateway: Gateway | None = None,
    provider: str | None = None,
) -> CheckedAnswer:
    store = store or get_rag_store()
    cfg = store.config
    # Borrower names and decision-asking words are left out of the search only, never the prompt.
    retrieval = await store.retrieve(search_text(question, case_names), source_set)
    hits = retrieval.hits
    answer = CheckedAnswer(
        id=str(uuid.uuid4()),
        question=question,
        source_set=source_set,
        case_id=case_id,
        asked_at=datetime.now(UTC).isoformat(),
        status="no_support",
        sentences=[],
        citations=[],
        passages=[],
        comparison=None,
        facts_to_check=[],
        notice=None,
        removed_sentences=0,
        retrieved=[
            {**found, "direct": h.direct}
            for h, found in zip(hits, retrieval.record.passages, strict=True)
        ],
        search=retrieval.record.as_dict(),
    )
    if source_set == "regulation_x":
        answer.notice = cfg.regulation_notice
    if not hits:
        return answer  # Feature Design 5.5: no passage, no model call

    facts = "\n".join(f"- {clean_text(f)}" for f in case_facts) or "(no case attached)"
    tier: Tier | None = None
    if routing_enabled() and provider is None and TASK in load_routing_config().assistants.tasks:
        tier = (await asyncio.to_thread(route_question, question)).tier
    used: list[int] = []
    tokens = [0, 0]
    while True:
        call = await (gateway or get_gateway()).run(
            TASK,
            PROMPT_ID,
            {
                "question": clean_text(question),
                "passages": format_passages(hits),
                "case_facts": facts,
                "max_quote_chars": cfg.max_quote_chars,
            },
            GuidelineAnswerResult,
            provider=provider,
            tier=tier,
        )
        out = call.output
        tokens = [tokens[0] + call.input_tokens, tokens[1] + call.output_tokens]
        answer.model = {
            "provider": call.provider,
            "model": call.model,
            "prompt_id": call.prompt_id,
            "input_tokens": tokens[0],
            "output_tokens": tokens[1],
        }

        answer.removed = []
        for sentence in out.sentences if out.status == "answered" else []:
            markers, reason = _check_sentence(sentence, hits, cfg.max_quote_chars)
            if reason:
                answer.removed.append({"text": sentence.text, "reason": reason})
                continue
            answer.sentences.append({"text": sentence.text, "citations": markers})
            used.extend(m for m in markers if m not in used)
        # The checks left a light answer with nothing: try the stronger model once.
        if tier != LIGHT or answer.sentences or not answer.removed:
            break
        tier = STANDARD
    answer.removed_sentences = len(answer.removed)
    if not answer.sentences:
        return answer

    # Markers are renumbered 1..n in the order they are first cited, and only cited passages
    # are returned, so every marker on screen opens a passage.
    renumber = {old: new for new, old in enumerate(used, start=1)}
    for s in answer.sentences:
        s["citations"] = [renumber[m] for m in s["citations"]]
    cited_hits = [hits[old - 1] for old in used]
    answer.status = "answered"
    answer.citations = [
        {"marker": renumber[old], "passage_id": hits[old - 1].passage.id} for old in used
    ]
    answer.passages = [passage_out(store, h) for h in cited_hits]
    if out.comparison is not None:
        markers = [renumber[m] for m in out.comparison.markers if m in renumber]
        sources = {cited_hits[m - 1].source.id for m in markers}
        if len(markers) >= 2 and len(sources) >= 2:
            answer.comparison = {"topic": out.comparison.topic, "markers": markers}
    if case_facts:
        answer.facts_to_check = [f for f in out.facts_to_check if not decision_words(f)]
    if any(h.source.kind == "regulation" for h in cited_hits):
        answer.notice = cfg.regulation_notice
    return answer
