"""Which search finds the right passage in the Personal Banking policy library?

    uv run python -m app.evaluation.pl_retrieval            # needs the embeddings model (Bedrock)

Four ways of searching the same library, on a fixed set of questions whose right passages are
known (``QUESTIONS``, written for this comparison and not yet reviewed by a person):

* keyword      BM25 words only (what the library uses today: no vectors are prepared for it)
* meaning      embeddings only: passages whose meaning is close enough to the question
* hybrid       keyword and meaning combined by reciprocal rank fusion
* hybrid+graph hybrid, then the passages the hits link to are added (``refers_to`` links)

The vectors are held in memory (``MemoryVectorRepository``), so nothing is written to
``rag_chunks`` and none of these passages reaches the mortgage library. A question with no right
passage ("no support") should return nothing; what it does return is counted as noise.
Search settings come from ``backend/config/rag.yaml``; only the mode changes between rows.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.agents.personal_banking.case import policy_store
from app.rag.store import RagStore

SOURCE_SET = "guidelines"
TOP_K = 6
MODES = ("keyword", "meaning", "hybrid", "hybrid+graph")


@dataclass(frozen=True)
class Question:
    text: str
    expected: tuple[str, ...]  # the passages that answer it (none: nothing in the library does)
    need_all: bool = False  # a multi-step question needs every expected passage, not just one


QUESTIONS: tuple[Question, ...] = (
    Question("How old must a borrower be to apply?", ("bb-addendum.BB-02",)),
    Question("What is the minimum credit score?", ("bb-addendum.BB-16",)),
    Question(
        "How many days overdue counts as arrears?",
        ("bb-addendum.BB-18", "cp-v09.App-A-history"),
    ),
    Question(
        "How much money must a borrower have left over each month after paying their debts?",
        ("bb-addendum.BB-08", "cp-v09.s8"),
    ),
    Question("How recent must a payslip be?", ("bb-addendum.BB-23",)),
    Question(
        "What happens to the repayment period when the borrower is close to retiring?",
        ("bb-addendum.BB-13", "cp-v09.s8-retirement"),
    ),
    Question("How is the interest rate for a loan worked out?", ("bb-rates.rate-sheet",)),
    Question(
        "Who has to be screened for money laundering and sanctions?",
        ("cp-v09.s19", "cbb-aml-cft.cdd"),
    ),
    Question(
        "What extra steps apply to a customer who holds a senior public office?",
        ("cbb-aml-cft.pep",),
    ),
    Question("How long must identity records be kept?", ("cbb-aml-cft.records",)),
    Question(
        "What must a borrower be told in writing when a credit report leads to a refused loan?",
        ("fair-credit-reporting.adverse-action",),
    ),
    Question(
        "Can a lending decision be made by software alone?",
        ("data-protection.automated-decisions",),
    ),
    Question("How quickly must a complaint be answered?", ("cbb-market-conduct.complaints",)),
    Question(
        "Who is allowed to sign off an exception to the credit policy?",
        ("cp-v09.s12", "cbb-credit-risk.delegation"),
    ),
    Question(
        "What identity checks and record keeping apply to a politically exposed person?",
        (
            "cbb-aml-cft.pep",
            "cbb-aml-cft.cdd",
            "cbb-aml-cft.identity",
            "cbb-aml-cft.records",
        ),
        need_all=True,
    ),
    Question(
        "After a bureau report is used against a borrower, how can they challenge it?",
        ("fair-credit-reporting.adverse-action", "fair-credit-reporting.dispute"),
        need_all=True,
    ),
    Question("What is the maximum loan to value for a jumbo mortgage?", ()),
    Question("How do I reset my online banking password?", ()),
)


@dataclass(frozen=True)
class Outcome:
    question: Question
    returned: tuple[str, ...]

    @property
    def found(self) -> bool:
        wanted = set(self.question.expected)
        got = wanted & set(self.returned)
        if not wanted:
            return not self.returned  # nothing should come back
        return got == wanted if self.question.need_all else bool(got)

    @property
    def noise(self) -> int:
        """Passages returned for a question the library cannot answer."""
        return 0 if self.question.expected else len(self.returned)


def summarise(outcomes: list[Outcome]) -> dict[str, Any]:
    answerable = [o for o in outcomes if o.question.expected]
    silent = [o for o in outcomes if not o.question.expected]
    return {
        "answered": sum(o.found for o in answerable),
        "answerable": len(answerable),
        "quiet": sum(o.found for o in silent),
        "no_support": len(silent),
        "noise": sum(o.noise for o in silent),
        "returned": round(sum(len(o.returned) for o in outcomes) / max(len(outcomes), 1), 1),
    }


async def _search(store: RagStore, mode: str, question: str) -> tuple[str, ...]:
    config = store.config
    allowed = store.allowed(SOURCE_SET)
    if mode == "meaning":
        assert store.meaning is not None
        matches = await store.meaning.matches(question, allowed)
        return tuple(pid for pid, _ in matches[:TOP_K])
    meaning, store.meaning = store.meaning, (store.meaning if mode != "keyword" else None)
    store.config = config.model_copy(update={"graph_expand": mode == "hybrid+graph"})
    try:
        found = await store.retrieve(question, SOURCE_SET, TOP_K)
    finally:
        store.config, store.meaning = config, meaning
    return tuple(h.passage.id for h in found.hits)


async def compare(
    store: RagStore, questions: tuple[Question, ...] = QUESTIONS
) -> dict[str, list[Outcome]]:
    return {
        mode: [Outcome(q, await _search(store, mode, q.text)) for q in questions] for mode in MODES
    }


def render(results: dict[str, list[Outcome]]) -> str:
    lines = [
        f"{'mode':<14}{'answered':>10}{'quiet':>8}{'noise':>7}{'avg returned':>14}",
    ]
    for mode, outcomes in results.items():
        s = summarise(outcomes)
        lines.append(
            f"{mode:<14}{s['answered']:>7}/{s['answerable']:<2}{s['quiet']:>5}/{s['no_support']:<2}"
            f"{s['noise']:>6}{s['returned']:>14}"
        )
    lines.append("")
    lines.append("per question (1 = found what it needed, 0 = not):")
    first = next(iter(results.values()))
    for i, q in enumerate(first):
        marks = "  ".join(f"{int(results[m][i].found)}" for m in results)
        lines.append(f"  {marks}   {q.question.text[:78]}")
    return "\n".join(lines)


def show_detail(results: dict[str, list[Outcome]], on: Callable[[str], None] = print) -> None:
    for i, q in enumerate(next(iter(results.values()))):
        on(f"\n{q.question.text}\n  expected: {list(q.question.expected) or 'nothing'}")
        for mode, outcomes in results.items():
            on(f"  {mode:<13} {list(outcomes[i].returned)}")


async def main() -> None:
    from app.rag.meaning import prepare
    from app.rag.vectors import MemoryVectorRepository

    store = policy_store()
    state = await prepare(store, repository=MemoryVectorRepository())
    print(f"meaning index: {state} ({store.meaning.model if store.meaning else None})")
    if state != "ready":
        raise SystemExit("the embeddings model is not available, so only keyword search can run")
    results = await compare(store)
    print(render(results))
    show_detail(results)


if __name__ == "__main__":
    asyncio.run(main())
