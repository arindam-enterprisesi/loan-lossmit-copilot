"""Copies the SAP replica's rows into schema ``sap`` (the copy step of the SAP sync).

Each table is read through Supabase's REST API in stable key order, converted to the column types
(SAP dates and times, exact ``Decimal`` amounts, text kept as text so leading zeros survive) and
upserted on its SAP key in ONE transaction, so a failure part way leaves that table as it was. The
replica drops the SAP client column (MANDT and friends); this fills it with ``SAP_CLIENT``.

Every table gets one ``integration_events`` row whose id carries a hash of the rows read. Running
the copy again with unchanged data finds that event completed and copies nothing; changed rows give
a new event and update only their own rows (an upsert, so no duplicates). A failed copy is recorded
on its event (the error type and the retry count, never row values) and can simply be run again.
The copy only adds and updates: a row deleted at the source stays in ``sap`` until someone removes
it on purpose. Only this package writes to schema ``sap``.

Logs hold table names and row counts, never the key and never a row.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import SapBase
from app.db.enums import IntegrationEventType, ProcessingStatus
from app.db.models import IntegrationEvent
from app.db.sap_spec import DATE_TYPES, NUMBER_TYPES, TIME_TYPES, SapTableSpec, load_all
from app.services.sap_sync.connection import CLIENT_COLUMNS, SPEC_DIR, TIMEOUT
from app.settings import Settings, get_settings

logger = logging.getLogger(__name__)
console = logging.getLogger("uvicorn.error")

SOURCE_SYSTEM = "sap-replica"
TARGET_SYSTEM = "copilot"
PAGE_SIZE = 1000  # Supabase's default cap on rows per request
CHUNK_ROWS = 500  # rows per INSERT; the widest table has 184 columns, well under the parameter cap

COPIED, UNCHANGED, FAILED = "copied", "unchanged", "failed"


@dataclass(frozen=True)
class TableResult:
    table: str
    status: str  # copied | unchanged | failed
    rows: int = 0
    error: str | None = None  # the error type only, never a value


class SourceError(Exception):
    """The replica could not be read as expected."""


# --- reading ----------------------------------------------------------------------------------


async def fetch_rows(
    client: httpx.AsyncClient, spec: SapTableSpec, schema: str
) -> list[dict[str, Any]]:
    """Every row of the table, in key order, 1,000 at a time. Amounts come back as ``Decimal``."""
    order = ",".join(k for k in spec.key if k not in CLIENT_COLUMNS)
    rows: list[dict[str, Any]] = []
    offset = 0
    name = spec.table_name
    while True:
        params = {"select": "*", "order": order, "limit": str(PAGE_SIZE), "offset": str(offset)}
        response = await client.get(
            f"/rest/v1/{name}", params=params, headers={"Accept-Profile": schema}
        )
        if response.status_code == 404 and name == spec.table_name:
            name = spec.name  # some replicas keep the upper-case SAP name
            continue
        if response.status_code not in (200, 206):
            raise SourceError(f"HTTP {response.status_code}")
        page = json.loads(response.text, parse_float=Decimal)
        if not isinstance(page, list):
            raise SourceError("unexpected response")
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows
        offset += PAGE_SIZE


# --- converting -------------------------------------------------------------------------------


def _convert(sap_type: str, value: Any) -> Any:
    if value is None:
        return None
    if sap_type in DATE_TYPES:
        return date.fromisoformat(value) if isinstance(value, str) else value
    if sap_type in TIME_TYPES:
        return time.fromisoformat(value) if isinstance(value, str) else value
    if sap_type in NUMBER_TYPES:
        return value if isinstance(value, Decimal) else Decimal(str(value))
    return value if isinstance(value, str) else str(value)  # CHAR, NUMC ...: stay text


def row_hash(raw: dict[str, Any]) -> str:
    """A hash of the row as the replica gave it, to see whether anything changed."""
    text = json.dumps(raw, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def to_db_row(spec: SapTableSpec, raw: dict[str, Any], client_value: str) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for field in spec.fields:
        if field.name in raw:
            row[field.name] = _convert(field.sap_type, raw[field.name])
        elif field.name in CLIENT_COLUMNS:
            row[field.name] = client_value  # the replica leaves the client out
        else:
            row[field.name] = None
    empty = [k for k in spec.key if row.get(k) is None]
    if empty:
        raise ValueError(f"key column {empty[0]} is empty")
    row["source_hash"] = row_hash(raw)
    return row


def content_hash(rows: list[dict[str, Any]]) -> str:
    """One hash for the whole table as read: the same data always gives the same value."""
    digest = hashlib.sha256()
    for text in sorted(row_hash(r) for r in rows):
        digest.update(text.encode())
    return digest.hexdigest()


# --- writing ----------------------------------------------------------------------------------


async def _upsert(
    session: AsyncSession, spec: SapTableSpec, rows: list[dict[str, Any]], chunk: int
) -> None:
    table = SapBase.metadata.tables[f"sap.{spec.table_name}"]
    for start in range(0, len(rows), chunk):
        statement = pg_insert(table)
        update: dict[str, Any] = {
            c.name: statement.excluded[c.name] for c in table.columns if c.name not in spec.key
        }
        update["synced_at"] = sa.func.now()
        statement = statement.on_conflict_do_update(index_elements=list(spec.key), set_=update)
        await session.execute(statement, rows[start : start + chunk])


async def _event(session: AsyncSession, event_id: str) -> IntegrationEvent | None:
    return await session.scalar(
        sa.select(IntegrationEvent).where(IntegrationEvent.event_id == event_id)
    )


async def sync_table(
    session_factory: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    spec: SapTableSpec,
    settings: Settings,
    *,
    chunk: int = CHUNK_ROWS,
) -> TableResult:
    """Copy one table. Never raises: a failure comes back as a ``failed`` result."""
    entity = f"sap.{spec.table_name}"
    event_id: str | None = None
    try:
        raw_rows = await fetch_rows(client, spec, settings.supabase_schema)
        rows = [to_db_row(spec, raw, settings.sap_client) for raw in raw_rows]
        event_id = f"{SOURCE_SYSTEM}:{spec.table_name}:{content_hash(raw_rows)}"
        async with session_factory() as session, session.begin():
            event = await _event(session, event_id)
            if event is not None and event.processing_status is ProcessingStatus.COMPLETED:
                return TableResult(spec.name, UNCHANGED, len(rows))
            if event is None:
                event = IntegrationEvent(
                    source_system=SOURCE_SYSTEM,
                    target_system=TARGET_SYSTEM,
                    entity_type=entity,
                    event_type=IntegrationEventType.UPDATE,  # an upsert: insert or update
                    event_id=event_id,
                    processing_status=ProcessingStatus.PROCESSING,
                )
                session.add(event)
            else:
                event.processing_status = ProcessingStatus.PROCESSING
            await session.flush()
            await _upsert(session, spec, rows, chunk)
            event.processing_status = ProcessingStatus.COMPLETED
            event.processed_at = datetime.now(UTC)
            event.error = None
            event.payload = {"table": spec.name, "rows": len(rows)}  # counts only
        return TableResult(spec.name, COPIED, len(rows))
    except Exception as exc:
        error = type(exc).__name__
        logger.warning("SAP copy of %s failed: %s", entity, error)
        await _record_failure(session_factory, spec, event_id, error)
        return TableResult(spec.name, FAILED, error=error)


async def _record_failure(
    session_factory: async_sessionmaker[AsyncSession],
    spec: SapTableSpec,
    event_id: str | None,
    error: str,
) -> None:
    """Note the failure on the table's event (if the rows were read far enough to have one)."""
    if event_id is None:
        return
    try:
        async with session_factory() as session, session.begin():
            event = await _event(session, event_id)
            if event is None:
                session.add(
                    IntegrationEvent(
                        source_system=SOURCE_SYSTEM,
                        target_system=TARGET_SYSTEM,
                        entity_type=f"sap.{spec.table_name}",
                        event_type=IntegrationEventType.UPDATE,
                        event_id=event_id,
                        processing_status=ProcessingStatus.FAILED,
                        error=error,
                    )
                )
            else:
                event.processing_status = ProcessingStatus.FAILED
                event.retry_count += 1
                event.error = error
    except Exception as exc:  # the copy already failed; do not hide that behind this
        logger.warning(
            "could not record the failure of sap.%s: %s", spec.table_name, type(exc).__name__
        )


async def sync_all(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings | None = None,
    *,
    only: set[str] | None = None,
    specs: dict[str, SapTableSpec] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    chunk: int = CHUNK_ROWS,
    parallel: int = 4,
) -> list[TableResult]:
    """Copy the tables (all 30, or ``only`` these upper-case names), ``parallel`` at a time."""
    settings = settings or get_settings()
    if not settings.replica_configured or settings.supabase_url is None:
        raise SourceError("SUPABASE_URL and PUBLISHABLE_KEY are not both set")
    assert settings.publishable_key is not None
    specs = specs if specs is not None else load_all(SPEC_DIR)
    chosen = [s for name, s in sorted(specs.items()) if only is None or name in only]
    gate = asyncio.Semaphore(parallel)
    async with httpx.AsyncClient(
        base_url=settings.supabase_url,
        headers={"apikey": settings.publishable_key.get_secret_value()},
        timeout=TIMEOUT if transport is not None else httpx.Timeout(60.0, connect=10.0),
        transport=transport,
    ) as client:

        async def one(spec: SapTableSpec) -> TableResult:
            async with gate:
                return await sync_table(session_factory, client, spec, settings, chunk=chunk)

        results = await asyncio.gather(*(one(s) for s in chosen))
    copied = sum(r.rows for r in results if r.status == COPIED)
    console.info(
        "SAP copy: %d tables copied (%d rows), %d unchanged, %d failed",
        sum(1 for r in results if r.status == COPIED),
        copied,
        sum(1 for r in results if r.status == UNCHANGED),
        sum(1 for r in results if r.status == FAILED),
    )
    return list(results)
