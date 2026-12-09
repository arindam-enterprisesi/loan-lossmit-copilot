"""Ask the guideline assistant from the command line (reads ../.env for the provider keys).

uv run python -m app.rag.ask "How is overtime income evaluated?"
uv run python -m app.rag.ask --source-set regulation_x "An application is missing a document"
uv run python -m app.rag.ask --search-only "large deposits"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.rag import meaning
from app.rag.answer import NO_SUPPORT, CheckedAnswer, ask
from app.rag.sources import SOURCE_SETS
from app.rag.store import Retrieval, get_rag_store


async def _prepared() -> None:
    """With hybrid retrieval, have the passages' vectors ready before the question is searched."""
    store = get_rag_store()
    if store.config.retrieval == "hybrid":
        await meaning.prepare(store)


async def _search(question: str, source_set: str) -> Retrieval:
    await _prepared()
    return await get_rag_store().retrieve(question, source_set)


async def _answer(question: str, source_set: str, provider: str | None) -> CheckedAnswer:
    await _prepared()
    return await ask(question, source_set, provider=provider)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--source-set", choices=sorted(SOURCE_SETS), default="all")
    parser.add_argument("--provider", default=None)
    parser.add_argument("--search-only", action="store_true", help="retrieval only, no model call")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.search_only:
        found = asyncio.run(_search(args.question, args.source_set))
        for hit in found.hits:
            similarity = "   -" if hit.similarity is None else f"{hit.similarity:4.2f}"
            print(
                f"{hit.score:6.2f} {similarity} {'+'.join(hit.found_by):14} "
                f"{hit.passage.id}  {hit.passage.heading}"
            )
        why = f" ({found.record.reason})" if found.record.reason else ""
        print(f"search: {found.record.mode}{why}")
        return 0
    answer = asyncio.run(_answer(args.question, args.source_set, args.provider))
    if args.json:
        print(json.dumps(answer.public(), indent=2))
        return 0
    if answer.status != "answered":
        print(NO_SUPPORT)
    for s in answer.sentences:
        print(f"{s['text']} " + "".join(f"[{m}]" for m in s["citations"]))
    for c in answer.citations:
        print(f"  [{c['marker']}] {c['passage_id']}")
    if answer.comparison:
        print(f"Side by side: {answer.comparison['topic']} {answer.comparison['markers']}")
    if answer.removed_sentences:
        print(f"({answer.removed_sentences} sentence(s) removed by the citation checks)")
    if answer.notice:
        print(answer.notice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
