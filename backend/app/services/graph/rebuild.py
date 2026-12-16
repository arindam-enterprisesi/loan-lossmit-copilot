"""Rebuild the Neo4j copy of the rulebook from ``data/sources``.

uv run python -m app.services.graph.rebuild --rulebook          # only if the files changed
uv run python -m app.services.graph.rebuild --rulebook --force  # always
uv run python -m app.services.graph.rebuild --rulebook --dry-run  # counts, no Neo4j
uv run python -m app.services.graph.rebuild --case LM-0001      # one case's evidence trail
uv run python -m app.services.graph.rebuild --all-cases --dry-run  # every case, no Neo4j
uv run python -m app.services.graph.rebuild --case LM-0001 --dry-run --dump  # the nodes, as JSON
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.rag.store import get_rag_store
from app.services.graph import driver as drv
from app.services.graph import rulebook_builder, rulebook_loader, trace_builder, trace_loader


def current_rulebook() -> rulebook_builder.Rulebook:
    store = get_rag_store()
    return rulebook_builder.build(
        {s.id: s for s in store.source_info()},
        {pid: p for pid in store.passage_ids() if (p := store.raw(pid))},
        store.concepts,
    )


async def build_traces(cases: list[str] | None) -> list[trace_builder.Trace]:
    """The trail of each named case (or of every case), read from Postgres."""
    from app.db.session import get_sessionmaker
    from app.services.graph import trace_reader

    traces: list[trace_builder.Trace] = []
    async with get_sessionmaker()() as session:
        for ref in cases or await trace_reader.case_refs(session):
            traces.append(trace_builder.build(await trace_reader.read_case(session, ref)))
    return traces


async def _run(args: argparse.Namespace) -> int:
    book = current_rulebook() if args.rulebook else None
    traces = (
        await build_traces(None if args.all_cases else args.case)
        if (args.case or args.all_cases)
        else []
    )
    if book:
        print(f"rulebook {book.hash[:12]}: {book.counts()}")
    for t in traces:
        print(f"case {t.case_ref} {t.hash[:12]}: {t.counts()} skipped={t.skipped}")
        if args.dump:
            print(json.dumps({"nodes": t.nodes, "links": t.links}, default=str, indent=1))
    if args.dry_run:
        return 0
    if not drv.configured():
        print("NEO4J_URI is not set; nothing to load into", file=sys.stderr)
        return 1
    try:
        if book:
            changed = await rulebook_loader.load(drv.get_driver(), book, force=args.force)
            print("rulebook loaded" if changed else "rulebook already current")
        for t in traces:
            changed = await trace_loader.load(drv.get_driver(), t, force=args.force)
            print(f"case {t.case_ref} " + ("loaded" if changed else "already current"))
    finally:
        await drv.close_driver()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--rulebook", action="store_true", help="the guideline rulebook graph")
    parser.add_argument("--case", action="append", help="a case ref (LM-0001) or id; repeatable")
    parser.add_argument("--all-cases", action="store_true", help="every case's evidence trail")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--dump", action="store_true", help="with a case: print its nodes and links"
    )
    args = parser.parse_args(argv)
    if not (args.rulebook or args.case or args.all_cases):
        parser.error("say what to rebuild: --rulebook, --case REF or --all-cases")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
