"""The classic Researcher: one fixed question per finding or option, put to the guideline assistant.

Used when ``graph.agentic_underwriting`` or ``graph.agentic_lm`` is off. It is not an agent with
tools: ``ask`` is the guideline assistant (Feature 5), which has its own citation checks.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.llm.gateway import Gateway
from app.rag.answer import PROMPT_ID, ask
from app.rag.store import RagStore, get_rag_store


@dataclass(frozen=True)
class Question:
    key: str  # the finding ID or option it is for
    question: str
    source_set: str = "guidelines"


async def research(
    questions: Sequence[Question],
    *,
    case_facts: Sequence[str] = (),
    store: RagStore | None = None,
    gateway: Gateway | None = None,
    concurrency: int = 4,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ask the guideline assistant one question per finding or option (Feature 5).

    Only sentences that passed the assistant's citation checks are kept, so every reference
    resolves to a retrieved passage. ``searches`` records, for each question, how it was searched
    and every passage retrieved, cited or not.
    """
    store = store or get_rag_store()
    limit = asyncio.Semaphore(concurrency)

    async def one(q: Question) -> tuple[Question, Any]:
        async with limit:
            facts = case_facts if q.source_set == "regulation_x" else ()
            return q, await ask(
                q.question, q.source_set, case_facts=facts, store=store, gateway=gateway
            )

    results = await asyncio.gather(*(one(q) for q in questions))
    references: dict[str, dict[str, Any]] = {}
    facts_to_check: list[str] = []
    model: dict[str, Any] = {}
    for q, answer in results:
        model = answer.model or model
        facts_to_check += [f for f in answer.facts_to_check if f not in facts_to_check]
        by_marker = {c["marker"]: c["passage_id"] for c in answer.citations}
        for sentence in answer.sentences:
            for marker in sentence["citations"]:
                pid = by_marker[marker]
                ref = references.setdefault(
                    pid,
                    {"passage_id": pid, "summary": "", "for": [], "label": "", "source": ""},
                )
                if sentence["text"] not in ref["summary"]:
                    ref["summary"] = f"{ref['summary']} {sentence['text']}".strip()
                if q.key not in ref["for"]:
                    ref["for"].append(q.key)
        for p in answer.passages:
            if p["id"] in references:
                references[p["id"]]["label"] = p["label"]
                references[p["id"]]["source"] = f"{p['source_title']}, section {p['heading']}"
    output = {
        "questions": [{"key": q.key, "question": q.question} for q in questions],
        "references": list(references.values()),
        "facts_to_check": facts_to_check,
        "searches": [{"key": q.key, **(answer.search or {})} for q, answer in results],
    }
    return output, {**model, "prompt_id": PROMPT_ID}
