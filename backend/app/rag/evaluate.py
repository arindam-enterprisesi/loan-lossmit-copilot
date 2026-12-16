"""Evaluate the guideline search on fixed question sets (Feature Design 5.8).

    uv run python -m app.rag.evaluate                 # keyword search: no model call, no key
    uv run python -m app.rag.evaluate --mode all      # keyword, meaning and hybrid side by side
    uv run python -m app.rag.evaluate --sweep         # every passage text and cut-off
    uv run python -m app.rag.evaluate --answers --mode hybrid [--provider bedrock]

Two sets: the fixed questions below, and the reworded ones in ``eval_reworded.yaml``, which a person
reviews and freezes before any setting is chosen. Meaning and hybrid search make embedding calls;
``--answers`` also writes an answer to each fixed question.

Retrieval hit rate: the share of answerable questions whose expected passage is retrieved.
No-support accuracy: the share of unanswerable questions that retrieve nothing.
Citation validity (with ``--answers``): the share of returned sentences whose citations survived
the checks, and the share of answers that cite an expected passage.

The success criteria (specs/001-hybrid-guideline-search/spec.md):
SC-001 hybrid search passes every fixed question.
SC-002 it finds at least half, rounded up, of the reworded questions keyword search misses, and
       loses none keyword search finds.
SC-003 no reworded question without support retrieves anything. SC-003 comes before SC-002.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from app.llm.config import LLMConfig
from app.llm.embeddings import EmbeddingResult
from app.llm.gateway import GatewayError, get_gateway
from app.rag import meaning
from app.rag.config import get_rag_config
from app.rag.store import MeaningUnavailable, RagStore, build_store, get_rag_store
from app.rag.vectors import MemoryVectorRepository

MODES = ("keyword", "meaning", "hybrid")
PASSAGE_TEXTS = ("titled", "untitled", "sentences")
CUT_OFFS = tuple(Decimal(n).scaleb(-2) for n in range(20, 41))  # 0.20 to 0.40
REWORDED_PATH = Path(__file__).with_name("eval_reworded.yaml")

Row = dict[str, Any]


class EvaluationError(Exception):
    """The evaluation could not measure what it was asked to."""


@dataclass(frozen=True)
class EvalQuestion:
    question: str
    source_set: str
    expected: tuple[str, ...]  # any of these passages counts as a hit; () = no support expected


QUESTIONS: tuple[EvalQuestion, ...] = (
    EvalQuestion(
        "How is overtime income evaluated?",
        "all",
        ("fnma-sg.B3-3.1-01.variable", "fhlmc-guide.5303.1"),
    ),
    EvalQuestion(
        "What does the lender overlay say about overtime?", "guidelines", ("lender-overlay.LO-1",)
    ),
    EvalQuestion(
        "How recent must a pay stub be?", "guidelines", ("fnma-sg.B3-3.1-02", "fhlmc-guide.5302.2")
    ),
    EvalQuestion(
        "Which large deposits need a documented source?",
        "guidelines",
        ("fnma-sg.B3-4.2-02", "fhlmc-guide.5501.3", "lender-overlay.LO-3"),
    ),
    EvalQuestion(
        "What happens if a statement page is missing?",
        "guidelines",
        ("fnma-sg.B3-4.2-01", "fhlmc-guide.5501.3"),
    ),
    EvalQuestion(
        "How is the representative credit score chosen?",
        "guidelines",
        ("fnma-sg.B3-5.1-02", "fhlmc-guide.5203.1"),
    ),
    EvalQuestion(
        "Which monthly debts count in the debt-to-income ratio?",
        "guidelines",
        ("fnma-sg.B3-6-05", "fhlmc-guide.5401.2", "fnma-sg.B3-6-02"),
    ),
    EvalQuestion("Is a gift letter needed for gift funds?", "guidelines", ("fnma-sg.B3-4.3-04",)),
    EvalQuestion(
        "What is the lender's debt-to-income review level?", "guidelines", ("lender-overlay.LO-2",)
    ),
    EvalQuestion(
        "The application is missing a bank statement. What must the servicer do?",
        "regulation_x",
        ("reg-x-1024-41.b",),
    ),
    EvalQuestion(
        "How many days does a servicer have to evaluate a complete application?",
        "regulation_x",
        ("reg-x-1024-41.c.1",),
    ),
    EvalQuestion(
        "How many days delinquent before a foreclosure referral?",
        "regulation_x",
        ("reg-x-1024-41.f",),
    ),
    EvalQuestion("What does 1024.41(b) require?", "all", ("reg-x-1024-41.b",)),
    EvalQuestion(
        "When is a loan modification considered under Sample Investor A?",
        "guidelines",
        (
            "sample-investor-a-v1.loan-modification.1",
            "sample-investor-a-v1.loan-modification.2",
            "sample-investor-a-v1.loan-modification.3",
        ),
    ),
    EvalQuestion("What are the requirements for jumbo loans?", "all", ()),
    EvalQuestion("What is the state usury limit in Ohio?", "all", ()),
)

# Added with the servicing and underwriting passages of 2026-12-10 (guideline-graph-rag A3.6). They
# are kept apart from QUESTIONS so the fixed set that SC-001 measures does not change.
# The first group is plain retrieval. "Linked" questions are ones where the answer needs a second
# passage that the first one points to. "Alias" questions use an abbreviation or a lay term, and are
# expected to fail until the alias layer exists.
EXTENDED_QUESTIONS: tuple[EvalQuestion, ...] = (
    EvalQuestion(
        "What is the maximum term of a forbearance plan?", "guidelines", ("fnma-svc.D2-3.2-01",)
    ),
    EvalQuestion(
        "How many months of past-due payments can a payment deferral defer?",
        "guidelines",
        ("fnma-svc.D2-3.2-04",),
    ),
    EvalQuestion(
        "What payment limit applies to a Fannie Mae repayment plan?",
        "guidelines",
        ("fnma-svc.D2-3.2-02",),
    ),
    EvalQuestion(
        "How long is the Flex Modification trial period plan?",
        "guidelines",
        ("fnma-svc.D2-3.2-06",),
    ),
    EvalQuestion(
        "What is the waiting period after a foreclosure?", "guidelines", ("fnma-sg.B3-5.3-07",)
    ),
    EvalQuestion(
        "How old may a credit report be on the note date?", "guidelines", ("fnma-sg.B1-1-03",)
    ),
    EvalQuestion(
        "How long may a forbearance plan term be in the Freddie Mac Guide?",
        "guidelines",
        ("fhlmc-svc.9203.3.a",),
    ),
    EvalQuestion(
        "When must the servicer first contact the borrower before a forbearance plan ends?",
        "guidelines",
        ("fhlmc-svc.9203.3.c.contact",),
    ),
    EvalQuestion(
        "What is the longest repayment plan a Freddie Mac servicer may agree on its own?",
        "guidelines",
        ("fhlmc-svc.9203.2.d.authority",),
    ),
    EvalQuestion(
        "How much can the monthly repayment plan payment exceed the contractual mortgage payment?",
        "guidelines",
        ("fhlmc-svc.9203.2.d.authority",),
    ),
    EvalQuestion(
        "Which short sales may a Freddie Mac servicer agree without sending them to Freddie Mac?",
        "guidelines",
        ("fhlmc-svc.9204.b",),
    ),
    EvalQuestion(
        "How many months of past-due payments can a Freddie Mac payment deferral move?",
        "guidelines",
        ("fhlmc-svc.9203.4.e.terms",),
    ),
    EvalQuestion(
        "Which loans are excluded from a Freddie Mac payment deferral?",
        "guidelines",
        ("fhlmc-svc.9203.4.d",),
    ),
)
LINKED_QUESTIONS: tuple[EvalQuestion, ...] = (
    # (g) says the protection depends on when the complete application was received (c)(1).
    EvalQuestion(
        "Which passage says when a servicer must evaluate a complete application, "
        "and which says a foreclosure sale may not follow it?",
        "regulation_x",
        ("reg-x-1024-41.c.1", "reg-x-1024-41.g"),
    ),
    # a failed repayment plan sends the servicer to a deferral, then a Flex Modification.
    EvalQuestion(
        "What follows a Fannie Mae repayment plan that fails?",
        "guidelines",
        ("fnma-svc.D2-3.2-02", "fnma-svc.D2-3.2-04", "fnma-svc.D2-3.2-06"),
    ),
)
ALIAS_QUESTIONS: tuple[EvalQuestion, ...] = (
    EvalQuestion("What is a DIL?", "guidelines", ("fnma-svc.D2-3.3-02",)),
    EvalQuestion("What is DTI?", "guidelines", ("fnma-sg.B3-6-02", "fhlmc-guide.5401.2")),
    EvalQuestion("How does the lender treat OT pay?", "guidelines", ("lender-overlay.LO-1",)),
)

# User story 1, scenario 1: a condition for choosing settings, reported apart from SC-002.
STORY_EXAMPLE = EvalQuestion(
    "How old can a paycheck slip be?", "all", ("fnma-sg.B3-3.1-02", "fhlmc-guide.5302.2")
)


# --- the reworded set --------------------------------------------------------------------------


class _Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    source_set: Literal["guidelines", "regulation_x", "all"]
    expected: list[str]


class _RewordedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewed_by: str | None
    frozen_on: Any  # a date, or null until a person has reviewed the set
    questions: list[_Question]


@dataclass(frozen=True)
class RewordedSet:
    reviewed_by: str | None
    frozen_on: str | None
    questions: tuple[EvalQuestion, ...]

    @property
    def reviewed(self) -> bool:
        return bool(self.reviewed_by and self.frozen_on)

    def status(self) -> dict[str, Any]:
        return {
            "status": "reviewed" if self.reviewed else "unreviewed",
            "reviewed_by": self.reviewed_by,
            "frozen_on": self.frozen_on,
            "questions": len(self.questions),
        }


def load_reworded(path: Path = REWORDED_PATH) -> RewordedSet:
    raw = _RewordedFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    return RewordedSet(
        reviewed_by=raw.reviewed_by,
        frozen_on=str(raw.frozen_on) if raw.frozen_on else None,
        questions=tuple(
            EvalQuestion(q.question, q.source_set, tuple(q.expected)) for q in raw.questions
        ),
    )


# --- running the questions ---------------------------------------------------------------------


def _row(question: EvalQuestion, found: list[str], similarity: dict[str, float]) -> Row:
    expected = set(question.expected)
    return {
        "question": question.question,
        "source_set": question.source_set,
        "expected": list(question.expected),
        "found": found,
        "similarity": {pid: round(value, 4) for pid, value in similarity.items()},
        "ok": bool(set(found) & expected) if expected else not found,
    }


def keyword_rows(store: RagStore, questions: Sequence[EvalQuestion]) -> list[Row]:
    return [
        _row(q, [h.passage.id for h in store.search(q.question, q.source_set)], {})
        for q in questions
    ]


async def run_mode(store: RagStore, mode: str, questions: Sequence[EvalQuestion]) -> list[Row]:
    """One row per question. ``meaning`` is meaning matches alone: no section lookup, no words."""
    if mode == "keyword":
        return keyword_rows(store, questions)
    rows = []
    for q in questions:
        if mode == "meaning":
            if store.meaning is None:
                raise EvaluationError("search by meaning is not attached")
            try:
                allowed = store.allowed(q.source_set)
                matches = (await store.meaning.matches(q.question, allowed))[: store.config.top_k]
            except (MeaningUnavailable, GatewayError, TimeoutError) as exc:
                raise EvaluationError(f"search by meaning failed: {type(exc).__name__}") from exc
            rows.append(_row(q, [pid for pid, _ in matches], dict(matches)))
        else:
            found = await store.retrieve(q.question, q.source_set)
            if found.record.mode != "hybrid":
                # A fallback gives keyword results, which must not be counted as hybrid ones.
                raise EvaluationError(f"hybrid search used keywords only: {found.record.reason}")
            similarity = {
                h.passage.id: h.similarity for h in found.hits if h.similarity is not None
            }
            rows.append(_row(q, [h.passage.id for h in found.hits], similarity))
    return rows


def summarise(rows: Sequence[Row]) -> dict[str, Any]:
    answerable = [r for r in rows if r["expected"]]
    unanswerable = [r for r in rows if not r["expected"]]
    return {
        "questions": len(rows),
        "retrieval_hit_rate": f"{sum(bool(r['ok']) for r in answerable)}/{len(answerable)}",
        "no_support_accuracy": f"{sum(bool(r['ok']) for r in unanswerable)}/{len(unanswerable)}",
        "rows": list(rows),
    }


def retrieval_report(store: RagStore) -> dict[str, Any]:
    """Keyword search on the fixed questions."""
    return summarise(keyword_rows(store, QUESTIONS))


# --- the success criteria ----------------------------------------------------------------------


def sc001(rows: Sequence[Row]) -> dict[str, Any]:
    failed = [r["question"] for r in rows if not r["ok"]]
    return {"pass": not failed, "failed": failed}


def sc002(keyword: Sequence[Row], hybrid: Sequence[Row]) -> dict[str, Any]:
    answerable = [(k, h) for k, h in zip(keyword, hybrid, strict=True) if k["expected"]]
    misses = [h for k, h in answerable if not k["ok"]]
    found = sum(bool(h["ok"]) for h in misses)
    needed = (len(misses) + 1) // 2
    lost = [k["question"] for k, h in answerable if k["ok"] and not h["ok"]]
    return {
        "keyword_misses": len(misses),
        "found_by_hybrid": found,
        "needed": needed,
        "lost": lost,
        "pass": found >= needed and not lost,
    }


def sc003(rows: Sequence[Row]) -> dict[str, Any]:
    returned = [r["question"] for r in rows if not r["expected"] and r["found"]]
    return {"pass": not returned, "returned_something": returned}


# --- reports -----------------------------------------------------------------------------------


async def meaning_store(
    gateway: meaning.EmbeddingGateway | None = None, **settings: Any
) -> RagStore:
    """A store with search by meaning ready, its vectors held in memory (no database)."""
    base = get_rag_config()
    config = base.model_copy(
        update={
            "retrieval": "hybrid",
            # Quality is measured here, not speed: a slow call must not count as a miss.
            "query_timeout_seconds": Decimal(base.prepare_timeout_seconds),
            # Plain search is what is measured. The alias and link steps are switched on by the
            # four-way comparison (``expansion_report``), never by accident.
            "alias_expand": False,
            "graph_expand": False,
            **settings,
        }
    )
    store = build_store(config=config)
    state = await meaning.prepare(store, gateway or get_gateway(), MemoryVectorRepository())
    if state != "ready":
        reason = store.meaning.unavailable if store.meaning else None
        raise EvaluationError(f"search by meaning could not be prepared: {reason}")
    return store


async def comparison_report(
    modes: Sequence[str],
    *,
    gateway: meaning.EmbeddingGateway | None = None,
    reworded: RewordedSet | None = None,
) -> dict[str, Any]:
    reworded = reworded or load_reworded()
    keywords = build_store()
    store = await meaning_store(gateway) if set(modes) - {"keyword"} else None
    sets = {"existing": QUESTIONS, "reworded": reworded.questions}
    results: dict[str, Any] = {}
    for mode in modes:
        chosen = keywords if mode == "keyword" or store is None else store
        results[mode] = {
            name: summarise(await run_mode(chosen, mode, questions))
            for name, questions in sets.items()
        }
    config = (store or keywords).config
    report: dict[str, Any] = {
        "settings": {
            "version": config.version,
            "retrieval": get_rag_config().retrieval,
            "min_similarity": str(config.min_similarity),
            "passage_text": config.passage_text,
        },
        "reworded_set": reworded.status(),
        "modes": results,
    }
    if "hybrid" in results and store is not None:
        hybrid = results["hybrid"]
        [example] = await run_mode(store, "hybrid", (STORY_EXAMPLE,))
        report["criteria"] = {
            "SC-001": sc001(hybrid["existing"]["rows"]),
            "SC-002": sc002(keyword_rows(keywords, reworded.questions), hybrid["reworded"]["rows"]),
            "SC-003": sc003(hybrid["reworded"]["rows"]),
            "user_story_1_example": {k: example[k] for k in ("question", "found", "ok")},
        }
    return report


# --- the alias rewrite and linked passages, one at a time (guideline-graph-rag B4) ----------------

VARIANTS: dict[str, dict[str, bool]] = {
    "baseline": {"alias_expand": False, "graph_expand": False},
    "alias_only": {"alias_expand": True, "graph_expand": False},
    "graph_only": {"alias_expand": False, "graph_expand": True},
    "both": {"alias_expand": True, "graph_expand": True},
}


def _override_missed(store: RagStore, source_set: str, found: Sequence[str]) -> list[str]:
    """Passages shown whose overriding passage (in the same source set) is not shown."""
    allowed = store.allowed(source_set)
    overriding: dict[str, list[str]] = {}
    for pid in store.passage_ids():
        raw = store.raw(pid)
        if raw is not None and pid in allowed:
            for target in raw.overrides:
                overriding.setdefault(target, []).append(pid)
    return [f"{shown}<-{o}" for shown in found for o in overriding.get(shown, []) if o not in found]


async def _variant_rows(store: RagStore, questions: Sequence[EvalQuestion]) -> list[dict[str, Any]]:
    rows = []
    for q in questions:
        found = await store.retrieve(q.question, q.source_set)
        ids = [h.passage.id for h in found.hits]
        expected = set(q.expected)
        rows.append(
            {
                "question": q.question,
                "expected": list(q.expected),
                "found": ids,
                "added_by_graph": [h.passage.id for h in found.hits if h.found_by == ("graph",)],
                "any": bool(expected & set(ids)) if expected else not ids,
                "all": expected <= set(ids) if expected else not ids,
                "override_missed": _override_missed(store, q.source_set, ids),
            }
        )
    return rows


def _expansion_summary(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    answerable = [r for r in rows if r["expected"]]
    unanswerable = [r for r in rows if not r["expected"]]
    return {
        "questions": len(rows),
        "any_expected_found": f"{sum(r['any'] for r in answerable)}/{len(answerable)}",
        "all_expected_found": f"{sum(r['all'] for r in answerable)}/{len(answerable)}",
        "no_support_accuracy": f"{sum(r['any'] for r in unanswerable)}/{len(unanswerable)}",
        "override_missed": sum(bool(r["override_missed"]) for r in rows),
        "passages_added_by_graph": sum(len(r["added_by_graph"]) for r in rows),
    }


async def expansion_report(
    *,
    hybrid: bool = False,
    gateway: meaning.EmbeddingGateway | None = None,
    reworded: RewordedSet | None = None,
) -> dict[str, Any]:
    """Four settings (baseline, alias only, graph only, both) over every question set. Keyword
    search with the links in memory, or hybrid search (``gateway``, else the configured one)."""
    reworded = reworded or load_reworded()
    sets: dict[str, Sequence[EvalQuestion]] = {
        "existing": QUESTIONS,
        "reworded": reworded.questions,
        "extended": EXTENDED_QUESTIONS,
        "linked": LINKED_QUESTIONS,
        "alias": ALIAS_QUESTIONS,
    }
    base = get_rag_config()
    results: dict[str, Any] = {}
    for name, settings in VARIANTS.items():
        if not hybrid:
            store = build_store(config=base.model_copy(update={"retrieval": "lexical", **settings}))
        else:
            store = await meaning_store(gateway, **settings)
        per_set = {k: await _variant_rows(store, qs) for k, qs in sets.items()}
        results[name] = {
            "sets": {k: _expansion_summary(rows) for k, rows in per_set.items()},
            "all_questions": _expansion_summary([r for rows in per_set.values() for r in rows]),
            "rows": per_set,
        }
    return {
        "settings": {
            "version": base.version,
            "search": "hybrid" if hybrid else "keyword",
            "expand_limit": base.expand_limit,
            "max_hops": base.max_hops,
            "min_similarity": str(base.min_similarity),
            "passage_text": base.passage_text,
        },
        "reworded_set": reworded.status(),
        "variants": results,
    }


class _EachQuestionOnce:
    """An embedding gateway that sends a question once, however many settings are tried."""

    def __init__(self, gateway: meaning.EmbeddingGateway) -> None:
        self._gateway = gateway
        self._questions: dict[str, EmbeddingResult] = {}

    @property
    def config(self) -> LLMConfig:
        return self._gateway.config

    async def embed(
        self, task: str, texts: Sequence[str], *, kind: Literal["documents", "query"]
    ) -> EmbeddingResult:
        if kind != "query":
            return await self._gateway.embed(task, texts, kind=kind)
        if texts[0] not in self._questions:
            self._questions[texts[0]] = await self._gateway.embed(task, texts, kind=kind)
        return self._questions[texts[0]]


async def sweep_report(
    *,
    gateway: meaning.EmbeddingGateway | None = None,
    reworded: RewordedSet | None = None,
) -> dict[str, Any]:
    """The criteria for hybrid search at every passage text and cut-off."""
    once = _EachQuestionOnce(gateway or get_gateway())
    reworded = reworded or load_reworded()
    keyword = keyword_rows(build_store(), reworded.questions)
    rows: list[Row] = []
    for passage_text in PASSAGE_TEXTS:
        store = await meaning_store(once, passage_text=passage_text)
        base = store.config
        for cut_off in CUT_OFFS:
            store.config = base.model_copy(update={"min_similarity": cut_off})
            fixed = sc001(await run_mode(store, "hybrid", QUESTIONS))
            hybrid = await run_mode(store, "hybrid", reworded.questions)
            gap, uncovered = sc002(keyword, hybrid), sc003(hybrid)
            [example] = await run_mode(store, "hybrid", (STORY_EXAMPLE,))
            rows.append(
                {
                    "passage_text": passage_text,
                    "min_similarity": str(cut_off),
                    "SC-001": fixed["pass"],
                    "SC-002": f"{gap['found_by_hybrid']} of {gap['keyword_misses']} "
                    f"(needs {gap['needed']}), lost {len(gap['lost'])}",
                    "SC-003": uncovered["pass"],
                    "uncovered_returned": len(uncovered["returned_something"]),
                    "example": example["ok"],
                    "all_pass": fixed["pass"]
                    and gap["pass"]
                    and uncovered["pass"]
                    and example["ok"],
                }
            )
    return {"reworded_set": reworded.status(), "rows": rows}


def format_sweep(report: dict[str, Any]) -> str:
    status = report["reworded_set"]["status"]
    warning = " (do not choose settings from these figures)" if status == "unreviewed" else ""

    def mark(passed: bool) -> str:
        return "pass" if passed else "fail"

    lines = [
        f"reworded set: {status}{warning}",
        f"{'passage_text':12} {'cut-off':7} {'SC-001':6} {'SC-002':28} {'SC-003':10} "
        f"{'example':7} all",
    ]
    for r in report["rows"]:
        uncovered = f"{mark(r['SC-003'])} ({r['uncovered_returned']})"
        lines.append(
            f"{r['passage_text']:12} {r['min_similarity']:7} {mark(r['SC-001']):6} "
            f"{r['SC-002']:28} {uncovered:10} {mark(r['example']):7} "
            f"{'YES' if r['all_pass'] else 'no'}"
        )
    return "\n".join(lines)


async def answer_report(store: RagStore, provider: str | None) -> dict[str, Any]:
    from app.rag.answer import ask

    rows = []
    kept = removed = cites_expected = answered = 0
    for q in QUESTIONS:
        a = await ask(q.question, q.source_set, store=store, provider=provider)
        cited = {c["passage_id"] for c in a.citations}
        kept += len(a.sentences)
        removed += a.removed_sentences
        if q.expected and a.status == "answered":
            answered += 1
            cites_expected += bool(cited & set(q.expected))
        rows.append(
            {
                "question": q.question,
                "status": a.status,
                "search": (a.search or {}).get("mode"),
                "cited": sorted(cited),
                "sentences": len(a.sentences),
                "removed": a.removed,
                "model": a.model,
            }
        )
    return {
        "citation_validity": f"{kept}/{kept + removed} sentences kept",
        "answers_citing_an_expected_passage": f"{cites_expected}/{answered}",
        "rows": rows,
    }


async def _evaluate(args: argparse.Namespace, gateway: meaning.EmbeddingGateway | None) -> str:
    if args.expansion:
        report = await expansion_report(hybrid=args.with_meaning, gateway=gateway)
        if not args.rows:
            for variant in report["variants"].values():
                variant.pop("rows")
        return json.dumps(report, indent=2)
    if args.sweep:
        return format_sweep(await sweep_report(gateway=gateway))
    modes = MODES if args.mode == "all" else (args.mode,)
    report = await comparison_report(modes, gateway=gateway)
    if args.answers:
        store = await meaning_store(gateway) if "hybrid" in modes else get_rag_store()
        report["answers"] = await answer_report(store, args.provider)
    return json.dumps(report, indent=2)


def main(argv: list[str] | None = None, *, gateway: meaning.EmbeddingGateway | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--mode", choices=(*MODES, "all"), default="keyword")
    parser.add_argument("--sweep", action="store_true", help="every passage text and cut-off")
    parser.add_argument("--answers", action="store_true", help="also write the answers")
    parser.add_argument(
        "--expansion", action="store_true", help="baseline, alias only, graph only and both"
    )
    parser.add_argument(
        "--with-meaning", action="store_true", help="--expansion with hybrid search"
    )
    parser.add_argument("--rows", action="store_true", help="--expansion with every question")
    parser.add_argument("--provider", default=None, help="the model that writes the answers")
    args = parser.parse_args(argv)
    if args.answers and args.mode == "meaning":
        parser.error("answers are written from keyword or hybrid search")
    try:
        print(asyncio.run(_evaluate(args, gateway)))
    except EvaluationError as exc:
        print(f"evaluation stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
