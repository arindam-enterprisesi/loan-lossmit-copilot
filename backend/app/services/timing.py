"""The compliance clock's date rules (specs/002-lm-agent-pipeline research R13, task T085).

Pure code: a date a person recorded, a period from the timing settings and a holiday list give a
date and its working. Nothing is guessed: with nothing to count from, or a year the holiday list
does not cover, there is no date and the reason is said. Nothing here says whether anyone complied
(CLAUDE.md rules 1 and 3).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

Counting = Literal["calendar_days", "excluding_weekends_and_holidays"]
Comparison = Literal["at_least", "more_than"]
Status = Literal["not_computed", "open", "due_soon", "overdue", "dealt_with"]

NOTHING_RECORDED = "The date this rule counts from has not been recorded."
CHECK_SALE = "Check whether a sale is scheduled."
SATURDAY = 5  # date.weekday()


@dataclass(frozen=True)
class Due:
    """A computed date with its working: ``{value, working}``."""

    value: date | None
    working: str

    @property
    def not_computed_reason(self) -> str | None:
        return None if self.value else self.working


@dataclass(frozen=True)
class SaleDistance:
    """How far from a foreclosure sale the paragraph describes its case."""

    days: int
    comparison: Comparison


def due_date(
    start: date | None,
    days: int,
    counting: Counting,
    *,
    holidays: Collection[date],
    years: Collection[int],
) -> Due:
    """``days`` after ``start``; the start day itself is not counted."""
    if start is None:
        return Due(None, NOTHING_RECORDED)
    if counting == "calendar_days":
        end = start + timedelta(days=days)
        return Due(end, f"{start.isoformat()} + {days} calendar days = {end.isoformat()}")
    counted: list[date] = []
    left_out: list[date] = []
    day = start
    while len(counted) < days:
        day += timedelta(days=1)
        if day.year not in years:
            return Due(None, f"The holiday list does not cover {day.year}, so no date is computed.")
        if day.weekday() >= SATURDAY:
            continue
        (left_out if day in holidays else counted).append(day)
    working = (
        f"{days} days after {start.isoformat()}, leaving out Saturdays, Sundays and legal public "
        f"holidays: {', '.join(d.isoformat() for d in counted)}."
    )
    if left_out:
        working += f" Holidays left out: {', '.join(d.isoformat() for d in left_out)}."
    return Due(day, f"{working} Due {day.isoformat()}.")


def status(due: date | None, date_in_use: date, *, lead_days: int, dealt_with: bool) -> Status:
    if dealt_with:
        return "dealt_with"
    if due is None:
        return "not_computed"
    if date_in_use > due:
        return "overdue"
    return "due_soon" if (due - date_in_use).days <= lead_days else "open"


def facts_to_check(
    distance: SaleDistance | None, counted_from: date | None, sale: date | None
) -> list[str]:
    """What a person should check about a foreclosure sale before relying on the item."""
    if distance is None:
        return []
    if sale is None:
        return [CHECK_SALE]
    if counted_from is None:
        return []
    apart = (sale - counted_from).days
    within = apart >= distance.days if distance.comparison == "at_least" else apart > distance.days
    if within:
        return []
    described = (
        f"{distance.days} days or more"
        if distance.comparison == "at_least"
        else f"more than {distance.days} days"
    )
    return [
        f"The recorded foreclosure sale date is {apart} days after the date counted from; the "
        f"paragraph describes {described} before a sale. Check whether it applies."
    ]
