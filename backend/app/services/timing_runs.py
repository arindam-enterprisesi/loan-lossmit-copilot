"""The case's compliance clock (specs/002-lm-agent-pipeline, tasks T084 to T086).

The timing settings (``backend/config/timing_rules.yaml``) say which dates exist; ``timing`` works
them out. An item is stored with its working whenever what it rests on changes, and the newest row
of a rule is the current one. A person, and only a person, marks an item dealt with or overrides one
of its holds, each with a reason; the action belongs to that item, so a new date needs a new one.

Statuses are judged against the case's reference date when it has one, otherwise today; recorded
times are always real. A hold stops a step until a person overrides it. Nothing here says whether
anyone complied, and no model is called.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa
import yaml
from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    CaseEventKind,
    DraftType,
    Permission,
    Pillar,
    TimingActionKind,
    TimingStep,
)
from app.db.models import Case, CaseEvent, TimingAction, TimingItem, User
from app.services import audit, case_events, timing
from app.services.analysis_config import ConfigUse, Label, _Strict
from app.services.auth_config import can
from app.services.config_versions import record_config_versions
from app.services.security import CurrentUser

DEFAULT_TIMING_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "timing_rules.yaml"
NOTICE = "Not legal advice; confirm with your compliance team."
NO_RULES = "No timing rules are configured, so no date is shown."
ON_HOLD = "on_hold"
HELD_STATUSES: tuple[timing.Status, ...] = ("open", "due_soon", "overdue")
# What a held step is called in a message.
STEP_NAMES: dict[tuple[TimingStep, DraftType | None], str] = {
    (TimingStep.SIGN_OFF, None): "recording your review",
    (TimingStep.RELEASE, DraftType.CASE_SUMMARY): "the release of the case summary",
    (TimingStep.RELEASE, DraftType.MISSING_DOCUMENT_REQUEST): (
        "the release of the missing-document request"
    ),
    (TimingStep.RELEASE, DraftType.BORROWER_STATUS_UPDATE): (
        "the release of the borrower status update"
    ),
}
REFUSALS = {
    "forbidden": "Only the loss mitigation specialist acts on a timing item.",
    "not_found": "This case has no such timing item.",
    "stale_item": "A newer item has replaced this one. Read the compliance clock again.",
    "already_recorded": "This has already been recorded for the item.",
    "not_held": "This item does not hold that step.",
    "reason_required": "Say why.",
}
STATUS_CODES = {"forbidden": 403, "not_found": 404, "stale_item": 409, "already_recorded": 409}


# --- settings -------------------------------------------------------------------------------


class SaleDistanceSpec(_Strict):
    days: int = Field(ge=1)
    comparison: timing.Comparison


class HoldSpec(_Strict):
    step: TimingStep
    draft_type: DraftType | None = None

    @model_validator(mode="after")
    def _a_release_names_its_communication(self) -> HoldSpec:
        if (self.step is TimingStep.RELEASE) != (self.draft_type is not None):
            raise ValueError("a release hold names a draft_type, and no other hold does")
        return self


class TimingRule(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    title: str = Field(min_length=1)
    passage_id: str = Field(min_length=1, max_length=100)
    event: CaseEventKind  # the recorded date it counts from
    days: int = Field(ge=1)
    counting: timing.Counting
    sale_distance: SaleDistanceSpec | None = None
    holds: list[HoldSpec]


class Holiday(_Strict):
    date: date
    name: str = Field(min_length=1)


class HolidayList(_Strict):
    source: str = Field(min_length=1)
    url: str = Field(min_length=1)
    copied_on: date
    years: list[int]
    dates: list[Holiday]

    @model_validator(mode="after")
    def _dates_are_in_the_years(self) -> HolidayList:
        if any(h.date.year not in self.years for h in self.dates):
            raise ValueError("every holiday must be in one of the listed years")
        return self


class TimingConfig(_Strict):
    version: str = Field(min_length=1, max_length=32)
    label: Label
    source: str = Field(min_length=1)
    lead_time_days: int = Field(ge=0)
    rules: list[TimingRule]
    holidays: HolidayList

    @model_validator(mode="after")
    def _rule_ids_are_unique(self) -> TimingConfig:
        if len({r.id for r in self.rules}) != len(self.rules):
            raise ValueError("two rules have the same id")
        return self


@dataclass(frozen=True)
class LoadedTimingConfig:
    config: TimingConfig
    content_hash: str

    def use(self) -> ConfigUse:
        c = self.config
        return ConfigUse(
            "pipeline_settings", "timing_rules", c.version, c.label, c.source, self.content_hash
        )


def load_timing_config(path: Path = DEFAULT_TIMING_CONFIG_PATH) -> LoadedTimingConfig:
    data = path.read_bytes()
    config = TimingConfig.model_validate(yaml.safe_load(data))
    return LoadedTimingConfig(config, hashlib.sha256(data).hexdigest())


@lru_cache
def get_timing_config() -> LoadedTimingConfig:
    return load_timing_config()


# --- items ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordedAction:
    action: TimingAction
    by_name: str


@dataclass(frozen=True)
class Hold:
    step: TimingStep
    draft_type: DraftType | None
    overridden: bool


@dataclass(frozen=True)
class ClockItem:
    item: TimingItem
    rule: TimingRule
    label: Literal["illustrative", "authoritative"]
    status: timing.Status
    holds: list[Hold]
    actions: list[RecordedAction]  # oldest first
    facts_to_check: list[str]


@dataclass(frozen=True)
class Clock:
    date_in_use: date
    date_source: Literal["reference_date", "today"]
    items: list[ClockItem]  # in the settings' order
    message: str | None


class TimingError(Exception):
    """Why an action was not recorded: a fixed code, wording and HTTP status."""

    def __init__(self, code: str) -> None:
        super().__init__(REFUSALS[code])
        self.code = code
        self.message = REFUSALS[code]
        self.status = STATUS_CODES.get(code, 422)


async def _lock(session: AsyncSession, case_id: uuid.UUID) -> None:
    """One writer of a case's timing rows at a time, until the transaction ends."""
    key = sa.func.hashtextextended(f"timing:{case_id}", 0)
    await session.execute(sa.select(sa.func.pg_advisory_xact_lock(key)))


async def _newest(session: AsyncSession, case_id: uuid.UUID) -> dict[str, TimingItem]:
    rows = await session.scalars(
        sa.select(TimingItem)
        .where(TimingItem.case_id == case_id)
        .order_by(TimingItem.created_at, TimingItem.id)
    )
    return {row.rule_id: row for row in rows}  # the last one of a rule wins


def _fingerprint(rule: TimingRule, content_hash: str, event: CaseEvent | None) -> str:
    read = [rule.id, content_hash, str(event.id) if event else None]
    return hashlib.sha256(json.dumps(read).encode("utf-8")).hexdigest()


async def refresh(session: AsyncSession, case_id: uuid.UUID) -> dict[str, TimingItem]:
    """The current item of each configured rule, by rule ID, storing a new one where what it rests
    on has changed. Nothing for a case that is not loss mitigation. The caller commits."""
    case = await session.get(Case, case_id)
    loaded = get_timing_config()
    if case is None or case.pillar is not Pillar.LOSS_MITIGATION or not loaded.config.rules:
        return {}
    values = await case_events.current_values(session, case_id)
    wanted = {
        r.id: (r, values.get(r.event), _fingerprint(r, loaded.content_hash, values.get(r.event)))
        for r in loaded.config.rules
    }

    def stale(found: dict[str, TimingItem]) -> list[str]:
        return [
            i for i, w in wanted.items() if i not in found or found[i].input_fingerprint != w[2]
        ]

    current = await _newest(session, case_id)
    if stale(current):
        await _lock(session, case_id)
        current = await _newest(session, case_id)  # someone else may have stored them
    if changed := stale(current):
        await record_config_versions(session, [loaded.use()])
        holidays = loaded.config.holidays
        for rule_id in changed:
            rule, event, fingerprint = wanted[rule_id]
            found = timing.due_date(
                event.event_date if event else None,
                rule.days,
                rule.counting,
                holidays={h.date for h in holidays.dates},
                years=holidays.years,
            )
            row = TimingItem(
                case_id=case_id,
                rule_id=rule.id,
                rules_version=loaded.config.version,
                passage_id=rule.passage_id,
                event_id=event.id if event else None,
                due_date=found.value,
                not_computed_reason=found.not_computed_reason,
                working=found.working,
                input_fingerprint=fingerprint,
                created_at=datetime.now(UTC),
            )
            session.add(row)
            await session.flush()
            await audit.record(
                session,
                actor_id=None,
                role="worker",
                action="lm.timing_computed",
                entity_type="timing_item",
                entity_id=row.id,
                case_id=case_id,
                after={
                    "rule": rule.id,
                    "due_date": found.value.isoformat() if found.value else None,
                    "version": loaded.config.version,
                },
            )
            current[rule_id] = row
    return {rule_id: current[rule_id] for rule_id in wanted}


async def load(session: AsyncSession, case_id: uuid.UUID) -> Clock:
    """The compliance clock as it stands. May store items; the caller commits to keep them."""
    case = await session.get(Case, case_id)
    assert case is not None
    reference = case.reference_date
    date_in_use = reference or datetime.now(UTC).date()
    source: Literal["reference_date", "today"] = "reference_date" if reference else "today"
    config = get_timing_config().config
    rows = await refresh(session, case_id)
    if not rows:
        return Clock(date_in_use, source, [], None if config.rules else NO_RULES)
    actions: dict[uuid.UUID, list[RecordedAction]] = {row.id: [] for row in rows.values()}
    found = await session.execute(
        sa.select(TimingAction, User.name)
        .join(User, User.id == TimingAction.by)
        .where(TimingAction.timing_item_id.in_(actions))
        .order_by(TimingAction.at, TimingAction.id)
    )
    for action, name in found.all():
        actions[action.timing_item_id].append(RecordedAction(action, name))
    values = await case_events.current_values(session, case_id)
    sale = values.get(CaseEventKind.FORECLOSURE_SALE_DATE)
    items = []
    for rule in config.rules:
        row = rows[rule.id]
        done = actions[row.id]
        overridden = {
            (a.action.step, a.action.draft_type)
            for a in done
            if a.action.kind is TimingActionKind.HOLD_OVERRIDE
        }
        counted_from = values.get(rule.event)
        distance = rule.sale_distance
        items.append(
            ClockItem(
                item=row,
                rule=rule,
                label=config.label,
                status=timing.status(
                    row.due_date,
                    date_in_use,
                    lead_days=config.lead_time_days,
                    dealt_with=any(a.action.kind is TimingActionKind.DEALT_WITH for a in done),
                ),
                holds=[
                    Hold(h.step, h.draft_type, (h.step, h.draft_type) in overridden)
                    for h in rule.holds
                ],
                actions=done,
                facts_to_check=timing.facts_to_check(
                    timing.SaleDistance(distance.days, distance.comparison) if distance else None,
                    counted_from.event_date if counted_from else None,
                    sale.event_date if sale else None,
                ),
            )
        )
    return Clock(date_in_use, source, items, None)


# --- holds ----------------------------------------------------------------------------------


def _holding(item: ClockItem) -> list[Hold]:
    """The holds in force: those of an open item that nobody has overridden."""
    if item.status not in HELD_STATUSES:
        return []
    return [h for h in item.holds if not h.overridden]


async def holds(
    session: AsyncSession, case_id: uuid.UUID, step: TimingStep, draft_type: DraftType | None = None
) -> list[ClockItem]:
    """The items holding this step now. The one place that decides it."""
    clock = await load(session, case_id)
    return [
        item
        for item in clock.items
        if any(h.step is step and h.draft_type == draft_type for h in _holding(item))
    ]


def held_message(items: Sequence[ClockItem]) -> str:
    named = "; ".join(f"“{i.rule.title}” (due {i.item.due_date})" for i in items)
    return (
        f"Held by an open timing item: {named}. Mark it dealt with or override the hold with a "
        "reason on the compliance clock."
    )


def held_details(items: Sequence[ClockItem]) -> dict[str, Any]:
    return {
        "items": [
            {
                "item_id": str(i.item.id),
                "rule_id": i.rule.id,
                "title": i.rule.title,
                "due_date": str(i.item.due_date),
            }
            for i in items
        ]
    }


def notes(clock: Clock) -> list[str]:
    """Alerts for items near or past their date, then the steps open items hold."""
    out = []
    for item in clock.items:
        if item.status == "due_soon":
            out.append(f"Timing item “{item.rule.title}” is due soon: {item.item.due_date}.")
        elif item.status == "overdue":
            out.append(f"Timing item “{item.rule.title}” is past its date: {item.item.due_date}.")
    for item in clock.items:
        for hold in _holding(item):
            step = STEP_NAMES[(hold.step, hold.draft_type)]
            out.append(f"Held: {step}, by the timing item “{item.rule.title}”.")
    return out


# --- what a person does ---------------------------------------------------------------------


async def _record_action(
    session: AsyncSession,
    user: CurrentUser,
    case_id: uuid.UUID,
    item_id: uuid.UUID,
    reason: str,
    kind: TimingActionKind,
    step: TimingStep | None = None,
    draft_type: DraftType | None = None,
) -> None:
    if not can(user.role, Permission.LOSS_MITIGATION_ACT):
        raise TimingError("forbidden")
    stored = await session.get(TimingItem, item_id)
    if stored is None or stored.case_id != case_id:
        raise TimingError("not_found")
    await _lock(session, case_id)
    clock = await load(session, case_id)
    item = next((i for i in clock.items if i.item.id == item_id), None)
    if item is None:
        raise TimingError("stale_item")
    why = reason.strip()
    if not why:
        raise TimingError("reason_required")
    if kind is TimingActionKind.DEALT_WITH:
        if item.status == "dealt_with":
            raise TimingError("already_recorded")
    else:
        hold = next((h for h in item.holds if h.step is step and h.draft_type == draft_type), None)
        if hold is not None and hold.overridden:
            raise TimingError("already_recorded")
        if hold is None or item.status not in HELD_STATUSES:
            raise TimingError("not_held")
    actor = uuid.UUID(user.id)
    session.add(
        TimingAction(
            case_id=case_id,
            rule_id=item.rule.id,
            timing_item_id=item_id,
            kind=kind,
            step=step,
            draft_type=draft_type,
            reason=why,
            by=actor,
            at=datetime.now(UTC),
        )
    )
    await session.flush()
    await audit.record(
        session,
        actor_id=actor,
        role=user.role.value,
        action="lm.timing_dealt_with"
        if kind is TimingActionKind.DEALT_WITH
        else "lm.timing_hold_overridden",
        entity_type="timing_item",
        entity_id=item_id,
        case_id=case_id,
        after={
            "rule": item.rule.id,
            "step": step.value if step else None,
            "type": draft_type.value if draft_type else None,
        },
        reason=why,
    )
    await session.commit()


async def mark_dealt_with(
    session: AsyncSession, user: CurrentUser, case_id: uuid.UUID, item_id: uuid.UUID, reason: str
) -> None:
    """Record that this person dealt with the item. Commits."""
    await _record_action(session, user, case_id, item_id, reason, TimingActionKind.DEALT_WITH)


async def override_hold(
    session: AsyncSession,
    user: CurrentUser,
    case_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    step: TimingStep,
    draft_type: DraftType | None,
    reason: str,
) -> None:
    """Let one held step proceed, with this person's reason. Commits."""
    kind = TimingActionKind.HOLD_OVERRIDE
    await _record_action(session, user, case_id, item_id, reason, kind, step, draft_type)
