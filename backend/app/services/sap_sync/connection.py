"""Checks the connection to the SAP replica in Supabase and what can be read through it.

The replica is reached through Supabase's REST API (PostgREST) with the project's publishable key,
sent in the ``apikey`` header only: a publishable key is not a JWT, so it must not be sent as a
bearer token. Row-Level Security decides what that key may read, so a table can be reachable and
still return nothing; the report says which.

Each SAP table in ``data/sap/spec`` is probed with one cheap request (one row, with the table's row
count). The probe keeps the row's column names, to compare with the spec, and throws the values
away: nothing read from the replica is logged or stored here. Logs hold the host, table names and
counts, never the key and never a row.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.db.sap_spec import BOOKKEEPING_COLUMNS, SapTableSpec, load_all
from app.settings import REPO_ROOT, Settings, get_settings

SPEC_DIR = REPO_ROOT / "data" / "sap" / "spec"
TIMEOUT = httpx.Timeout(6.0, connect=4.0)
# The API server's own console logger, so the message shows without any logging setup.
console = logging.getLogger("uvicorn.error")

# readable: rows came back. empty: the table answered but returned no rows (it may be empty, or
# Row-Level Security may be hiding its rows). missing: no such table in the exposed schema.
# denied: the key may not read it. error: anything else.
READABLE, EMPTY, MISSING, DENIED, ERROR = "readable", "empty", "missing", "denied", "error"

# The SAP client column of each table (MANDT, or CLIENT / RCLNT in some). A replica taken from one
# SAP client usually leaves it out; the loader then supplies the client itself, so its absence is
# expected and is reported separately from a real column mismatch.
CLIENT_COLUMNS = {"mandt", "client", "rclnt"}


@dataclass(frozen=True)
class TableProbe:
    table: str  # the spec's upper-case SAP name, for example VDARL
    status: str
    rows: int | None = None  # the table's row count, when the API gave one
    columns: tuple[str, ...] = ()  # column names of a row read (never its values)
    missing_columns: tuple[str, ...] = ()  # in the spec but not in the replica
    extra_columns: tuple[str, ...] = ()  # in the replica but not in the spec
    client_column_absent: bool = False  # the SAP client column is not in the replica
    detail: str = ""

    @property
    def columns_checked(self) -> bool:
        return bool(self.columns)


@dataclass(frozen=True)
class ConnectionReport:
    host: str
    reachable: bool
    key_accepted: bool
    probes: tuple[TableProbe, ...] = ()
    error: str | None = None
    notes: tuple[str, ...] = field(default=())

    def count(self, status: str) -> int:
        return sum(1 for p in self.probes if p.status == status)

    @property
    def ok(self) -> bool:
        """Reachable, the key accepted, and at least one SAP table answers."""
        return self.reachable and self.key_accepted and self.count(READABLE) + self.count(EMPTY) > 0

    @property
    def healthy(self) -> bool:
        """Connected and rows can actually be read: what a green console line promises."""
        return self.ok and self.count(READABLE) > 0

    @property
    def total_rows(self) -> int:
        return sum(p.rows or 0 for p in self.probes)

    def summary(self) -> str:
        """One console line; the host, counts and table names only."""
        if not self.reachable:
            return f"SAP replica (Supabase) NOT reachable at {self.host}: {self.error}"
        if not self.key_accepted:
            return (
                f"SAP replica (Supabase) reached at {self.host}, but the publishable key was "
                "rejected: check PUBLISHABLE_KEY in .env"
            )
        total = len(self.probes)
        readable, empty = self.count(READABLE), self.count(EMPTY)
        if readable + empty == 0:
            return (
                f"SAP replica (Supabase) reached at {self.host}, but none of the {total} SAP "
                f"tables can be read with this key ({self.count(MISSING)} not found in schema, "
                f"{self.count(DENIED)} denied): the tables may not be exposed or Row-Level "
                "Security hides them"
            )
        if readable == 0:
            return (
                f"SAP replica (Supabase) connected: {self.host}; all {total} SAP tables exist but "
                "returned no rows: the replica is empty, or Row-Level Security hides its rows "
                "from the publishable key (ask the project owner for a read policy)"
            )
        mismatched = sum(1 for p in self.probes if p.missing_columns or p.extra_columns)
        no_client = sum(1 for p in self.probes if p.client_column_absent)
        text = (
            f"SAP replica (Supabase) connected: {self.host}; {readable}/{total} SAP tables "
            f"readable ({self.total_rows} rows counted), {empty} empty or hidden, "
            f"{self.count(MISSING)} not found"
        )
        text += (
            f"; {mismatched} with columns that differ from the spec"
            if mismatched
            else "; columns match the specs"
        )
        if no_client:
            text += f" (the SAP client column is not in {no_client} tables: the loader supplies it)"
        return text


def _host(url: str) -> str:
    return urlparse(url).netloc or url


def _count_from(content_range: str | None) -> int | None:
    """``0-0/1234`` or ``*/0`` -> the total after the slash."""
    match = re.search(r"/(\d+)$", content_range or "")
    return int(match.group(1)) if match else None


def _compare_columns(
    spec: SapTableSpec, found: set[str]
) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    """(in the spec but not the replica, in the replica but not the spec, client column absent)."""
    expected = {f.name for f in spec.fields}
    bookkeeping = set(BOOKKEEPING_COLUMNS)
    client_absent = bool((expected & CLIENT_COLUMNS) - found)
    return (
        tuple(sorted(expected - found - CLIENT_COLUMNS)),
        tuple(sorted(found - expected - bookkeeping)),
        client_absent,
    )


async def _probe_table(
    client: httpx.AsyncClient, spec: SapTableSpec, schema: str
) -> tuple[TableProbe, bool]:
    """Probe one table. Returns the probe and whether the API rejected the key itself."""
    headers = {"Prefer": "count=exact", "Accept-Profile": schema}
    response: httpx.Response | None = None
    for name in (spec.table_name, spec.name):  # lower case first, then the upper-case name
        response = await client.get(
            f"/rest/v1/{name}", params={"select": "*", "limit": "1"}, headers=headers
        )
        if response.status_code != 404:
            break
    assert response is not None
    status_code = response.status_code
    text = response.text[:300]
    if status_code == 401 and "api key" in text.lower():
        return TableProbe(spec.name, DENIED, detail="the API rejected the key"), True
    if status_code in (401, 403):
        return TableProbe(spec.name, DENIED, detail=f"HTTP {status_code}"), False
    if status_code == 404:
        return TableProbe(spec.name, MISSING, detail="not in the exposed schema"), False
    if status_code not in (200, 206):
        return TableProbe(spec.name, ERROR, detail=f"HTTP {status_code}"), False

    rows = _count_from(response.headers.get("content-range"))
    body = response.json()
    if not body:
        return TableProbe(spec.name, EMPTY, rows=rows if rows is not None else 0), False
    found = set(body[0]) if isinstance(body, list) and isinstance(body[0], dict) else set()
    missing, extra, client_absent = _compare_columns(spec, {c.lower() for c in found})
    return (
        TableProbe(
            spec.name,
            READABLE,
            rows=rows,
            columns=tuple(sorted(found)),
            missing_columns=missing,
            extra_columns=extra,
            client_column_absent=client_absent,
        ),
        False,
    )


async def check_connection(
    settings: Settings | None = None,
    *,
    specs: dict[str, SapTableSpec] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ConnectionReport:
    """Probe the replica. Never raises: a failure comes back in the report."""
    settings = settings or get_settings()
    if not settings.replica_configured or settings.supabase_url is None:
        raise ValueError("SUPABASE_URL and PUBLISHABLE_KEY are not both set")
    assert settings.publishable_key is not None
    if specs is None:
        specs = load_all(SPEC_DIR) if Path(SPEC_DIR).is_dir() else {}
    host = _host(settings.supabase_url)
    key = settings.publishable_key.get_secret_value()
    try:
        async with httpx.AsyncClient(
            base_url=settings.supabase_url,
            headers={"apikey": key},
            timeout=TIMEOUT,
            transport=transport,
        ) as client:
            if not specs:
                # No specs to probe (the data folder is not in this image): reachability only.
                response = await client.get("/rest/v1/")
                accepted = not (response.status_code == 401 and "api key" in response.text.lower())
                return ConnectionReport(
                    host, True, accepted, notes=("no SAP specs found, tables not probed",)
                )
            gate = asyncio.Semaphore(8)

            async def one(spec: SapTableSpec) -> tuple[TableProbe, bool]:
                async with gate:
                    return await _probe_table(client, spec, settings.supabase_schema)

            results = await asyncio.gather(*(one(s) for _, s in sorted(specs.items())))
    except httpx.HTTPError as exc:
        return ConnectionReport(host, False, False, error=type(exc).__name__)
    rejected = any(flag for _probe, flag in results)
    return ConnectionReport(host, True, not rejected, tuple(p for p, _ in results))


async def log_startup_check() -> None:
    """Log one line saying whether the SAP replica is connected. Never raises, never blocks long."""
    settings = get_settings()
    if not settings.replica_configured:
        console.info("SAP replica (Supabase) not configured: SUPABASE_URL / PUBLISHABLE_KEY unset")
        return
    try:
        report = await asyncio.wait_for(check_connection(settings), timeout=15)
    except Exception as exc:  # a failed check must never stop the API from starting
        console.warning("SAP replica (Supabase) check failed: %s", type(exc).__name__)
        return
    (console.info if report.healthy else console.warning)(report.summary())
