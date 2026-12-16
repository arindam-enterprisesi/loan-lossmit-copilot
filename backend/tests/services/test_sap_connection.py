"""The connection check for the SAP replica in Supabase, against a fake HTTP server (no network).

The key is sent in the ``apikey`` header only (a publishable key is not a JWT), the check reports
which SAP tables can be read and whether their columns match the specs, and the console line says
honestly whether the replica is connected. The key and row values never reach a log line.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import app.main as main_module
from app.db.sap_spec import SapTableSpec, parse_spec
from app.services.sap_sync import connection
from app.services.sap_sync.check import render
from app.services.sap_sync.connection import (
    DENIED,
    EMPTY,
    MISSING,
    READABLE,
    ConnectionReport,
    check_connection,
    log_startup_check,
)
from app.settings import Settings

SECRET = "sb_publishable_SECRETVALUE123"
URL = "https://abcdefgh.supabase.co"


def _spec(name: str, *columns: str) -> SapTableSpec:
    lines = [f"# table: {name}", f"# key: {columns[0]}"] + [f"{c}|CHAR|4|" for c in columns]
    return parse_spec("\n".join(lines), name)


SPECS = {"VDARL": _spec("VDARL", "ranl", "bukrs"), "BUT000": _spec("BUT000", "partner", "type")}


def _settings(**changes: Any) -> Settings:
    values: dict[str, Any] = {"supabase_url": URL, "publishable_key": SECRET}
    return Settings(_env_file=None, **{**values, **changes})  # type: ignore[call-arg]


def _transport(handler: Any) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _rows(*row: dict[str, Any], total: int | None = None) -> httpx.Response:
    count = len(row) if total is None else total
    return httpx.Response(
        206 if row else 200,
        json=list(row),
        headers={"content-range": f"0-0/{count}" if row else "*/0"},
    )


async def _check(handler: Any, specs: dict[str, SapTableSpec] | None = None) -> ConnectionReport:
    return await check_connection(_settings(), specs=specs or SPECS, transport=_transport(handler))


# --- what is sent -----------------------------------------------------------------------------


async def test_the_key_goes_in_the_apikey_header_only_never_as_a_bearer_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _rows({"ranl": "1", "bukrs": "1000", "partner": "9", "type": "1"})

    await _check(handler)
    assert seen and all(r.headers["apikey"] == SECRET for r in seen)
    assert all("authorization" not in r.headers for r in seen)  # not a JWT
    assert all(r.url.params["limit"] == "1" for r in seen)  # one row, to learn the columns
    assert all(r.headers["prefer"] == "count=exact" for r in seen)
    assert all(r.headers["accept-profile"] == "public" for r in seen)
    assert {r.url.path for r in seen} == {"/rest/v1/vdarl", "/rest/v1/but000"}


async def test_another_schema_is_asked_for_by_name() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _rows()

    await check_connection(
        _settings(supabase_schema="sap_replica"), specs=SPECS, transport=_transport(handler)
    )
    assert {r.headers["accept-profile"] for r in seen} == {"sap_replica"}


# --- what is found ----------------------------------------------------------------------------


async def test_readable_tables_are_counted_and_their_columns_compared_with_the_spec() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("vdarl"):
            return _rows({"ranl": "MTG1", "bukrs": "1000"}, total=3)
        return _rows({"partner": "1", "type": "1", "extra_col": "x"}, total=7)

    report = await _check(handler)
    by_name = {p.table: p for p in report.probes}
    assert (by_name["VDARL"].status, by_name["VDARL"].rows) == (READABLE, 3)
    assert by_name["VDARL"].missing_columns == () and by_name["VDARL"].extra_columns == ()
    assert by_name["BUT000"].extra_columns == ("extra_col",)  # in the replica, not in the spec
    assert report.healthy and report.total_rows == 10
    assert "2/2 SAP tables readable (10 rows counted)" in report.summary()


async def test_an_absent_sap_client_column_is_expected_not_a_mismatch() -> None:
    """A replica taken from one SAP client leaves MANDT out; the loader supplies it."""
    specs = {"VDARL": _spec("VDARL", "mandt", "ranl", "bukrs")}
    report = await _check(lambda r: _rows({"ranl": "MTG1", "bukrs": "1000"}), specs)
    probe = report.probes[0]
    assert probe.missing_columns == () and probe.extra_columns == ()
    assert probe.client_column_absent
    summary = report.summary()
    assert "columns match the specs" in summary
    assert "the SAP client column is not in 1 tables: the loader supplies it" in summary
    assert "The SAP client column (MANDT/CLIENT/RCLNT) is not in 1 tables" in render(report)


async def test_a_replica_that_has_the_client_column_is_not_flagged() -> None:
    specs = {"VDARL": _spec("VDARL", "mandt", "ranl")}
    report = await _check(lambda r: _rows({"mandt": "100", "ranl": "MTG1"}), specs)
    assert not report.probes[0].client_column_absent
    assert "SAP client column" not in report.summary()


async def test_a_column_missing_from_the_replica_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("vdarl"):
            return _rows({"ranl": "MTG1"})  # bukrs is missing
        return _rows({"partner": "1", "type": "1"})

    report = await _check(handler)
    vdarl = next(p for p in report.probes if p.table == "VDARL")
    assert vdarl.missing_columns == ("bukrs",)
    assert "1 with columns that differ from the spec" in report.summary()
    assert "not in replica: bukrs" in render(report)


async def test_tables_that_answer_with_no_rows_are_not_called_healthy() -> None:
    report = await _check(lambda r: _rows())
    assert {p.status for p in report.probes} == {EMPTY}
    assert report.ok and not report.healthy
    summary = report.summary()
    assert "all 2 SAP tables exist but returned no rows" in summary
    assert "Row-Level Security" in summary


async def test_an_upper_case_table_name_is_tried_when_the_lower_case_one_is_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(("/vdarl", "/but000")):
            return httpx.Response(404, json={"code": "PGRST205"})
        return _rows({"ranl": "1", "bukrs": "1", "partner": "1", "type": "1"})

    report = await _check(handler)
    assert {p.status for p in report.probes} == {READABLE}


async def test_tables_not_in_the_schema_are_missing_and_forbidden_ones_are_denied() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "vdarl" in request.url.path.lower():
            return httpx.Response(404, json={"code": "PGRST205"})
        return httpx.Response(401, json={"message": "permission denied for table but000"})

    report = await _check(handler)
    statuses = {p.table: p.status for p in report.probes}
    assert statuses == {"VDARL": MISSING, "BUT000": DENIED}
    assert report.key_accepted and not report.ok


async def test_a_rejected_key_is_reported_without_echoing_it() -> None:
    report = await _check(lambda r: httpx.Response(401, json={"message": "Invalid API key"}))
    assert report.reachable and not report.key_accepted
    assert "publishable key was rejected" in report.summary()
    assert SECRET not in report.summary() and SECRET not in render(report)


async def test_an_unreachable_replica_is_reported_not_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name resolution failed")

    report = await _check(handler)
    assert not report.reachable and not report.ok
    assert report.summary() == (
        "SAP replica (Supabase) NOT reachable at abcdefgh.supabase.co: ConnectError"
    )


# --- the console line at startup -------------------------------------------------------------


async def test_startup_says_so_when_the_replica_is_not_configured(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection, "get_settings", lambda: _settings(supabase_url=None))
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        await log_startup_check()
    assert "not configured" in caplog.text


async def test_startup_logs_a_connected_line_with_the_host_and_never_the_key(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection, "get_settings", lambda: _settings())
    good = ConnectionReport(
        "abcdefgh.supabase.co",
        True,
        True,
        probes=(connection.TableProbe("VDARL", READABLE, rows=4, columns=("ranl",)),),
    )

    async def fake_check(settings: Settings) -> ConnectionReport:
        return good

    monkeypatch.setattr(connection, "check_connection", fake_check)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        await log_startup_check()
    record = caplog.records[-1]
    assert record.levelno == logging.INFO
    assert "connected: abcdefgh.supabase.co" in record.getMessage()
    assert SECRET not in caplog.text


async def test_startup_warns_when_nothing_can_be_read(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection, "get_settings", lambda: _settings())

    async def fake_check(settings: Settings) -> ConnectionReport:
        return ConnectionReport(
            "h", True, True, probes=(connection.TableProbe("VDARL", EMPTY, rows=0),)
        )

    monkeypatch.setattr(connection, "check_connection", fake_check)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        await log_startup_check()
    assert caplog.records[-1].levelno == logging.WARNING


async def test_a_failing_check_never_stops_the_app_and_logs_only_the_error_type(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection, "get_settings", lambda: _settings())

    async def boom(settings: Settings) -> ConnectionReport:
        raise RuntimeError(f"secret detail {SECRET}")

    monkeypatch.setattr(connection, "check_connection", boom)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        await log_startup_check()  # does not raise
    assert "check failed: RuntimeError" in caplog.text
    assert SECRET not in caplog.text


async def test_the_api_runs_the_check_when_it_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def fake() -> None:
        calls.append("checked")

    monkeypatch.setattr(main_module, "log_startup_check", fake)
    async with main_module.lifespan(main_module.app):
        assert calls == ["checked"]  # before the first request is served


# --- settings --------------------------------------------------------------------------------


def test_the_replica_is_configured_only_with_both_settings() -> None:
    assert _settings().replica_configured
    assert not _settings(supabase_url=None).replica_configured
    assert not _settings(publishable_key=None).replica_configured
    assert not _settings(supabase_url="  ", publishable_key="").replica_configured  # blank = unset


def test_the_url_is_tidied_and_must_be_http() -> None:
    assert _settings(supabase_url=f"{URL}/").supabase_url == URL
    assert _settings(supabase_url=f"{URL}/rest/v1").supabase_url == URL  # the REST address pasted
    with pytest.raises(ValidationError, match="must start with https"):
        _settings(supabase_url="abcdefgh.supabase.co")


def test_the_key_is_never_shown_when_settings_are_printed() -> None:
    settings = _settings()
    assert SECRET not in repr(settings) and SECRET not in str(settings)
    assert settings.publishable_key is not None
    assert settings.publishable_key.get_secret_value() == SECRET
