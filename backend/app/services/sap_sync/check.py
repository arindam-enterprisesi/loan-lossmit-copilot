"""``python -m app.services.sap_sync.check``: is the SAP replica reachable, and does it match?

Prints one line per SAP table (readable, empty, missing or denied, its row count, and any column
that differs from ``data/sap/spec``) and the same summary line the API logs at startup. Reads one
row per table to learn its column names; no value is printed. Exit code 0 when the replica is
reachable, the key is accepted and at least one table answers, otherwise 1.
"""

from __future__ import annotations

import asyncio
import sys

from app.services.sap_sync.connection import ConnectionReport, check_connection
from app.settings import get_settings


def render(report: ConnectionReport) -> str:
    lines = [report.summary(), ""]
    for probe in report.probes:
        rows = "" if probe.rows is None else f"{probe.rows} rows"
        line = f"  {probe.table:9} {probe.status:9} {rows:>12}"
        if probe.detail:
            line += f"  {probe.detail}"
        lines.append(line)
        if probe.missing_columns:
            lines.append(f"            not in replica: {', '.join(probe.missing_columns)}")
        if probe.extra_columns:
            lines.append(f"            not in spec:    {', '.join(probe.extra_columns)}")
    absent = [p.table for p in report.probes if p.client_column_absent]
    if absent:
        lines.append("")
        lines.append(
            f"  The SAP client column (MANDT/CLIENT/RCLNT) is not in {len(absent)} tables; "
            "the loader supplies it."
        )
    if report.probes and not any(p.columns_checked for p in report.probes):
        lines.append("")
        lines.append("  Column names could not be compared: no table returned a row.")
    lines.extend(f"  note: {n}" for n in report.notes)
    return "\n".join(lines)


def main() -> int:
    settings = get_settings()
    if not settings.replica_configured:
        print("SUPABASE_URL and PUBLISHABLE_KEY are not both set in .env")
        return 1
    report = asyncio.run(check_connection(settings))
    print(render(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
