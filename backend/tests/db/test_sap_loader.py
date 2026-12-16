"""The copy of the SAP replica into schema ``sap`` (B4, copy step), against a fake REST server.

The fake server holds a few SAP rows and honours the paging and ordering the loader asks for. The
real database is the test one. Covered: types (exact amounts, dates, times, leading zeros kept),
the client column the replica leaves out, paging over 1,000 rows, a rerun that copies nothing,
changed rows updating in place, a failure that rolls back its whole table, and that no value or
key reaches a log line or an event.
"""

from __future__ import annotations

import json
import logging
from datetime import date, time
from decimal import Decimal
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.sap_spec import parse_spec
from app.services.sap_sync import loader
from app.services.sap_sync.loader import COPIED, FAILED, UNCHANGED, sync_all
from app.settings import Settings

SECRET = "sb_publishable_SECRETVALUE123"

VDARL = parse_spec(
    "\n".join(
        [
            "# table: VDARL",
            "# key: mandt bukrs sarchiv ranl",
            "MANDT|CLNT|3|Client",
            "BUKRS|CHAR|4|Company Code",
            "SARCHIV|CHAR|1|Archiving indicator",
            "RANL|CHAR|13|Contract Number",
            "BANTRAG|CURR|13|Capital applied for",
            "DANTRAG|DATS|8|Entry date",
            "TERF|TIMS|6|Time",
            "SANLF|NUMC|3|Product category",
        ]
    ),
    "VDARL",
)
BUT000 = parse_spec(
    "\n".join(
        [
            "# table: BUT000",
            "# key: client partner",
            "CLIENT|CLNT|3|Client",
            "PARTNER|CHAR|10|Business Partner Number",
            "NAME_LAST|CHAR|40|Last name",
        ]
    ),
    "BUT000",
)
SPECS = {"VDARL": VDARL, "BUT000": BUT000}


def _loan(n: int = 1, **changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "bukrs": "1000",
        "sarchiv": "",
        "ranl": f"MTG{n:010d}",
        "bantrag": 300000.5,
        "dantrag": "2026-09-15",
        "terf": "10:15:00",
        "sanlf": "030",  # a code with a leading zero: must stay text
    }
    return row | changes


def _settings(**changes: Any) -> Settings:
    values: dict[str, Any] = {"supabase_url": "https://abc.supabase.co", "publishable_key": SECRET}
    return Settings(_env_file=None, **{**values, **changes})  # type: ignore[call-arg]


class FakeReplica:
    """A REST server holding table rows; it honours limit, offset and order."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        self.tables = tables
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        name = request.url.path.rsplit("/", 1)[-1]
        if name not in self.tables:
            return httpx.Response(404, json={"code": "PGRST205"})
        rows = list(self.tables[name])
        order = request.url.params.get("order", "")
        if order:
            rows.sort(key=lambda r: tuple(str(r.get(k)) for k in order.split(",")))
        limit, offset = int(request.url.params["limit"]), int(request.url.params["offset"])
        # Amounts as JSON numbers, like PostgREST sends them.
        return httpx.Response(200, content=json.dumps(rows[offset : offset + limit]))


async def _copy(
    session_factory: async_sessionmaker[AsyncSession],
    replica: FakeReplica,
    *,
    only: set[str] | None = None,
    chunk: int = 500,
) -> list[loader.TableResult]:
    return await sync_all(
        session_factory,
        _settings(),
        only=only,
        specs=SPECS,
        transport=httpx.MockTransport(replica),
        chunk=chunk,
        parallel=1,  # the test connection is shared, so one table at a time
    )


async def _all(session: AsyncSession, table: str) -> list[Any]:
    return list(
        (await session.execute(sa.text(f"SELECT * FROM sap.{table} ORDER BY 1, 2, 3, 4"))).all()
    )


async def test_rows_are_copied_with_their_types_and_the_client_the_replica_leaves_out(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica(
        {"vdarl": [_loan()], "but000": [{"partner": "1000000123", "name_last": "Smith"}]}
    )
    results = await _copy(session_factory, replica)
    assert {r.table: (r.status, r.rows) for r in results} == {
        "BUT000": (COPIED, 1),
        "VDARL": (COPIED, 1),
    }
    row = (await _all(session, "vdarl"))[0]._mapping
    assert row["mandt"] == "100"  # SAP_CLIENT: the replica has no client column
    assert (row["bukrs"], row["sarchiv"], row["ranl"]) == ("1000", "", "MTG0000000001")
    assert row["bantrag"] == Decimal("300000.5") and isinstance(row["bantrag"], Decimal)
    assert row["dantrag"] == date(2026, 9, 15) and row["terf"] == time(10, 15, 0)
    assert row["sanlf"] == "030"  # the leading zero survived
    assert row["synced_at"] is not None and len(row["source_hash"]) == 64
    assert (await _all(session, "but000"))[0]._mapping["client"] == "100"


async def test_amounts_keep_every_digit_instead_of_going_through_a_float(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    # A float would turn 1234567890.123456 into 1234567890.1234560013 on the way.
    body = json.dumps([_loan()]).replace("300000.5", "1234567890.123456")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("vdarl"):
            return httpx.Response(200, content=body)
        return httpx.Response(200, content="[]")

    await sync_all(
        session_factory,
        _settings(),
        specs=SPECS,
        transport=httpx.MockTransport(handler),
        parallel=1,
    )
    row = (await _all(session, "vdarl"))[0]._mapping
    assert row["bantrag"] == Decimal("1234567890.123456")


async def test_a_table_larger_than_one_page_is_read_in_full_and_in_order(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    rows = [_loan(n) for n in range(2300)]  # three pages of 1,000
    replica = FakeReplica({"vdarl": rows, "but000": []})
    results = await _copy(session_factory, replica, only={"VDARL"}, chunk=400)
    assert [(r.table, r.status, r.rows) for r in results] == [("VDARL", COPIED, 2300)]
    count = (await session.execute(sa.text("SELECT count(*) FROM sap.vdarl"))).scalar_one()
    assert count == 2300
    offsets = [int(r.url.params["offset"]) for r in replica.requests]
    assert offsets == [0, 1000, 2000]
    assert all(r.url.params["order"] == "bukrs,sarchiv,ranl" for r in replica.requests)  # no client


async def test_a_rerun_with_unchanged_data_copies_nothing(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica({"vdarl": [_loan(1), _loan(2)], "but000": []})
    first = await _copy(session_factory, replica, only={"VDARL"})
    stamp = (await session.execute(sa.text("SELECT max(synced_at) FROM sap.vdarl"))).scalar_one()
    second = await _copy(session_factory, replica, only={"VDARL"})
    assert (first[0].status, second[0].status) == (COPIED, UNCHANGED)
    assert (await session.execute(sa.text("SELECT count(*) FROM sap.vdarl"))).scalar_one() == 2
    assert (
        await session.execute(sa.text("SELECT max(synced_at) FROM sap.vdarl"))
    ).scalar_one() == stamp
    events = (
        await session.execute(sa.text("SELECT count(*) FROM integration_events"))
    ).scalar_one()
    assert events == 1  # the same content is the same event


async def test_changed_rows_update_in_place_and_new_rows_are_added(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica({"vdarl": [_loan(1), _loan(2)], "but000": []})
    await _copy(session_factory, replica, only={"VDARL"})
    replica.tables["vdarl"] = [_loan(1, bantrag=999.0), _loan(2), _loan(3)]
    result = await _copy(session_factory, replica, only={"VDARL"})
    assert (result[0].status, result[0].rows) == (COPIED, 3)
    rows = {r._mapping["ranl"]: r._mapping["bantrag"] for r in await _all(session, "vdarl")}
    assert rows == {
        "MTG0000000001": Decimal("999.0"),
        "MTG0000000002": Decimal("300000.5"),
        "MTG0000000003": Decimal("300000.5"),
    }
    events = (
        await session.execute(sa.text("SELECT count(*) FROM integration_events"))
    ).scalar_one()
    assert events == 2  # a new event for the changed content


async def test_a_failure_rolls_back_the_whole_table_and_a_rerun_completes_it(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    good = [_loan(1), _loan(2)]
    bad = _loan(3, ranl="X" * 40)  # longer than the 13-character column
    replica = FakeReplica({"vdarl": [*good, bad], "but000": []})
    result = await _copy(session_factory, replica, only={"VDARL"}, chunk=2)  # chunk 1 ok, 2 fails
    assert (result[0].status, result[0].error) == (FAILED, "DBAPIError")
    assert (await session.execute(sa.text("SELECT count(*) FROM sap.vdarl"))).scalar_one() == 0
    event = (
        await session.execute(
            sa.text("SELECT processing_status, retry_count, error, payload FROM integration_events")
        )
    ).one()
    assert (event.processing_status, event.retry_count, event.error) == ("failed", 0, "DBAPIError")

    replica.tables["vdarl"] = good  # fixed at the source
    again = await _copy(session_factory, replica, only={"VDARL"})
    assert (again[0].status, again[0].rows) == (COPIED, 2)
    assert (await session.execute(sa.text("SELECT count(*) FROM sap.vdarl"))).scalar_one() == 2


async def test_a_row_with_no_key_is_refused_before_anything_is_written(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica({"vdarl": [_loan(1), _loan(2, ranl=None)], "but000": []})
    result = await _copy(session_factory, replica, only={"VDARL"})
    assert (result[0].status, result[0].error) == (FAILED, "ValueError")
    assert (await session.execute(sa.text("SELECT count(*) FROM sap.vdarl"))).scalar_one() == 0


async def test_an_upper_case_table_name_is_tried_when_the_lower_case_one_is_not_found(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica({"VDARL": [_loan()], "BUT000": []})
    result = await _copy(session_factory, replica, only={"VDARL"})
    assert result[0].status == COPIED


async def test_a_table_the_replica_does_not_have_fails_that_table_only(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    replica = FakeReplica({"vdarl": [_loan()]})  # no but000 at all
    results = {r.table: r for r in await _copy(session_factory, replica)}
    assert results["VDARL"].status == COPIED
    assert (results["BUT000"].status, results["BUT000"].error) == (FAILED, "SourceError")


async def test_events_logs_and_results_hold_counts_never_values_or_the_key(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    caplog: pytest.LogCaptureFixture,
) -> None:
    replica = FakeReplica({"vdarl": [_loan(n) for n in range(3)], "but000": []})
    with caplog.at_level(logging.INFO):
        results = await _copy(session_factory, replica)
    event = (
        await session.execute(
            sa.text(
                "SELECT entity_type, event_id, payload, error FROM integration_events "
                "WHERE entity_type = 'sap.vdarl'"
            )
        )
    ).one()
    assert event.payload == {"table": "VDARL", "rows": 3}
    assert event.event_id.startswith("sap-replica:vdarl:") and event.error is None
    everything = caplog.text + repr(results) + str(event)
    assert SECRET not in everything
    assert "MTG000000" not in everything and "300000" not in everything  # no row value


def test_the_sap_client_setting_is_three_digits() -> None:
    assert _settings().sap_client == "100"
    assert _settings(sap_client="200").sap_client == "200"
    for bad in ("10", "1000", "abc", ""):
        with pytest.raises(ValueError):
            _settings(sap_client=bad)


def test_every_spec_table_has_a_model_the_loader_can_write(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.db.base import SapBase
    from app.db.sap_spec import load_all
    from app.services.sap_sync.connection import SPEC_DIR

    for spec in load_all(SPEC_DIR).values():
        assert f"sap.{spec.table_name}" in SapBase.metadata.tables
