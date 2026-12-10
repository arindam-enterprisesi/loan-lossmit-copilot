"""The compliance clock's date rules and settings (task T082, spec 002 story 5). Pure: no database
and no model. The holiday dates used by the rule tests are the test's own, except where the shipped
settings are what is checked.
"""

from __future__ import annotations

import re
from datetime import date

import pytest
from pydantic import ValidationError

from app.db.enums import CaseEventKind, DraftType, TimingStep
from app.rag.store import get_rag_store
from app.services import timing
from app.services.timing_runs import TimingConfig, get_timing_config

BUSINESS = "excluding_weekends_and_holidays"
CALENDAR = "calendar_days"
YEARS = (2026,)
HOLIDAYS = frozenset({date(2026, 10, 12), date(2026, 11, 11)})


def due(
    start: date | None,
    days: int,
    counting: timing.Counting = BUSINESS,
    holidays: frozenset[date] = HOLIDAYS,
    years: tuple[int, ...] = YEARS,
) -> timing.Due:
    return timing.due_date(start, days, counting, holidays=holidays, years=years)


def test_five_days_from_receipt_leave_out_weekends() -> None:
    found = due(date(2026, 10, 14), 5)

    assert found.value == date(2026, 10, 21)
    assert found.not_computed_reason is None
    assert "2026-10-15, 2026-10-16, 2026-10-19, 2026-10-20, 2026-10-21" in found.working


def test_a_holiday_inside_the_span_moves_the_date() -> None:
    found = due(date(2026, 10, 8), 5, holidays=frozenset({date(2026, 10, 12)}))

    assert found.value == date(2026, 10, 16)
    assert "2026-10-12" in found.working
    assert due(date(2026, 10, 8), 5, holidays=frozenset()).value == date(2026, 10, 15)


@pytest.mark.parametrize(
    ("start", "days", "expected"),
    [(date(2026, 8, 1), 120, date(2026, 11, 29)), (date(2026, 10, 16), 30, date(2026, 11, 15))],
)
def test_calendar_days(start: date, days: int, expected: date) -> None:
    found = due(start, days, CALENDAR)

    assert found.value == expected
    assert f"{start.isoformat()} + {days} calendar days = {expected.isoformat()}" in found.working


def test_a_year_the_holiday_list_does_not_cover_gives_no_date() -> None:
    found = due(date(2026, 12, 29), 5)

    assert found.value is None
    assert found.not_computed_reason == found.working
    assert "2027" in found.working
    assert due(date(2026, 12, 29), 5, CALENDAR).value == date(2027, 1, 3)


def test_nothing_to_count_from_gives_no_date() -> None:
    found = due(None, 5)

    assert found.value is None
    assert found.not_computed_reason


@pytest.mark.parametrize(
    ("day", "today", "dealt_with", "expected"),
    [
        (None, date(2026, 10, 16), False, "not_computed"),
        (date(2026, 10, 21), date(2026, 10, 16), False, "open"),
        (date(2026, 10, 21), date(2026, 10, 18), False, "due_soon"),
        (date(2026, 10, 21), date(2026, 10, 21), False, "due_soon"),
        (date(2026, 10, 21), date(2026, 10, 22), False, "overdue"),
        (date(2026, 10, 21), date(2026, 10, 22), True, "dealt_with"),
        (None, date(2026, 10, 16), True, "dealt_with"),
    ],
)
def test_status_is_judged_against_the_date_in_use(
    day: date | None, today: date, dealt_with: bool, expected: str
) -> None:
    assert timing.status(day, today, lead_days=3, dealt_with=dealt_with) == expected


def test_without_a_sale_date_a_person_is_asked_to_check_one() -> None:
    rule = timing.SaleDistance(days=45, comparison="at_least")

    assert timing.facts_to_check(rule, date(2026, 10, 14), None) == [
        "Check whether a sale is scheduled."
    ]
    assert timing.facts_to_check(None, date(2026, 10, 14), None) == []


@pytest.mark.parametrize(
    ("comparison", "days", "sale", "flagged"),
    [
        ("at_least", 45, date(2026, 11, 28), False),  # 45 days after
        ("at_least", 45, date(2026, 11, 27), True),
        ("more_than", 37, date(2026, 11, 21), False),  # 38 days after
        ("more_than", 37, date(2026, 11, 20), True),
    ],
)
def test_a_sale_closer_than_the_paragraph_describes_is_pointed_out(
    comparison: timing.Comparison, days: int, sale: date, flagged: bool
) -> None:
    rule = timing.SaleDistance(days=days, comparison=comparison)

    found = timing.facts_to_check(rule, date(2026, 10, 14), sale)

    assert bool(found) is flagged
    assert all("sale date" in f and "Check" in f for f in found)


def test_the_shipped_rules_are_the_three_of_the_research_and_illustrative() -> None:
    loaded = get_timing_config()
    config = loaded.config

    assert config.label == "illustrative"
    assert config.lead_time_days == 3
    assert [(r.passage_id, r.event, r.days, r.counting) for r in config.rules] == [
        ("reg-x-1024-41.b", CaseEventKind.APPLICATION_RECEIVED, 5, BUSINESS),
        ("reg-x-1024-41.f", CaseEventKind.EARLIEST_UNPAID_DUE_DATE, 120, CALENDAR),
        ("reg-x-1024-41.c.1", CaseEventKind.APPLICATION_COMPLETE, 30, CALENDAR),
    ]
    assert [(h.step, h.draft_type) for r in config.rules for h in r.holds] == [
        (TimingStep.RELEASE, DraftType.BORROWER_STATUS_UPDATE)
    ]
    assert all(get_rag_store().passage(r.passage_id) for r in config.rules)
    banned = re.compile(r"\b(approv|den(y|ie|ia)|offer|eligib|qualif)", re.IGNORECASE)
    assert not any(banned.search(r.title) for r in config.rules)


def test_the_shipped_holidays_come_from_the_official_list_with_where_and_when() -> None:
    holidays = get_timing_config().config.holidays

    assert holidays.url.startswith("https://www.opm.gov/")
    assert holidays.copied_on == date(2026, 12, 3)
    assert holidays.years == [2026, 2027]
    dates = {h.date for h in holidays.dates}
    assert {date(2026, 7, 3), date(2026, 10, 12), date(2027, 12, 31)} <= dates
    assert len(dates) == 23  # 11 in each year, and the New Year holiday observed in 2027


@pytest.mark.parametrize(
    "change",
    [
        {"holds": [{"step": "release"}]},  # a release hold names its communication
        {"holds": [{"step": "sign_off", "draft_type": "case_summary"}]},
        {"days": 0},
        {"counting": "business"},
    ],
)
def test_a_rule_that_does_not_make_sense_is_refused(change: dict[str, object]) -> None:
    data = get_timing_config().config.model_dump(mode="json")
    data["rules"] = [{**data["rules"][0], **change}]

    with pytest.raises(ValidationError):
        TimingConfig.model_validate(data)
