"""``python -m app.services.sap_sync.load [--copy-only] [TABLE ...]``: copy and link the replica.

Copies the replica into schema ``sap`` (all 30 tables, or only the names given), then links what
was copied to the common layer: parties, loans, loan parties and snapshots (``--copy-only`` skips
that). The database is the one in ``DATABASE_URL`` and must be at the latest migration
(``alembic upgrade head``). Safe to run again: unchanged tables are skipped, changed rows are
updated in place and records that exist are left alone. Prints counts, never a row value. Exit
code 0 when nothing failed.
"""

from __future__ import annotations

import asyncio
import sys

from app.db.session import get_sessionmaker
from app.services.sap_sync.loader import FAILED, SourceError, TableResult, sync_all
from app.services.sap_sync.mapper import MapResult, map_sap_to_common
from app.settings import get_settings


def render(results: list[TableResult]) -> str:
    lines = [
        f"  {r.table:9} {r.status:9} {r.rows:>6} rows" + (f"  {r.error}" if r.error else "")
        for r in results
    ]
    copied = sum(r.rows for r in results if r.status == "copied")
    lines.append("")
    lines.append(
        f"  {sum(1 for r in results if r.status == 'copied')} copied ({copied} rows), "
        f"{sum(1 for r in results if r.status == 'unchanged')} unchanged, "
        f"{sum(1 for r in results if r.status == FAILED)} failed"
    )
    return "\n".join(lines)


def render_link(result: MapResult) -> str:
    if result.status == "unchanged":
        return "  link: nothing new (the common layer is already up to date)"
    return (
        f"  link: {result.parties} parties, {result.addresses} addresses, {result.loans} loans, "
        f"{result.loan_parties} loan parties, {result.snapshots} snapshots created"
        + (f", {result.skipped} rows could not be linked" if result.skipped else "")
    )


async def _run(
    only: set[str] | None, copy_only: bool
) -> tuple[list[TableResult], MapResult | None]:
    results = await sync_all(get_sessionmaker(), get_settings(), only=only)
    if copy_only or only is not None or any(r.status == FAILED for r in results):
        return results, None  # link only after a complete, clean copy
    async with get_sessionmaker()() as session, session.begin():
        return results, await map_sap_to_common(session)


def main(argv: list[str]) -> int:
    copy_only = "--copy-only" in argv
    only = {a.upper() for a in argv if not a.startswith("--")} or None
    try:
        results, linked = asyncio.run(_run(only, copy_only))
    except SourceError as exc:
        print(f"cannot copy: {exc}")
        return 1
    print(render(results))
    if linked is not None:
        print(render_link(linked))
    return 1 if any(r.status == FAILED for r in results) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
