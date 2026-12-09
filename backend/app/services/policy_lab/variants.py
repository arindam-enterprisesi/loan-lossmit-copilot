"""A challenger: a copy of the policy pack with some values replaced."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.credit_policy import Parameter, PolicyPack
from app.services.policy_lab import engine
from app.services.policy_lab.settings import LabSettings, get_settings

# (lower key, upper key, whether they may be equal). Checked after the changes are applied.
ORDER = (
    ("dsr_target_max", "dsr_exception_above", True),
    ("dsr_exception_above", "dsr_prohibited_above", True),
    ("score_elevated_from", "score_standard_from", True),
    ("score_standard_from", "score_low_from", True),
    ("amount_min", "amount_max", False),
    ("term_min_months", "term_max_months", False),
    ("variable_income_reduction", "other_income_reduction", True),
)
WHOLE_UNITS = ("months", "days", "score", "years")


class ChangeError(ValueError):
    pass


@dataclass(frozen=True)
class Change:
    parameter_id: str
    value: Decimal

    def to_json(self) -> dict[str, str]:
        return {"parameter_id": self.parameter_id, "value": str(self.value)}


def parse_changes(items: Iterable[Mapping[str, Any]]) -> tuple[Change, ...]:
    found = []
    for item in items:
        try:
            value = Decimal(str(item["value"]).strip())
        except (InvalidOperation, KeyError) as exc:
            raise ChangeError("Each change needs a parameter and a number.") from exc
        found.append(Change(str(item.get("parameter_id", "")), value))
    return tuple(found)


def order_problems(pack: PolicyPack, on: date) -> list[str]:
    problems = []
    for low_key, high_key, may_equal in ORDER:
        low, high = pack.value(low_key, on), pack.value(high_key, on)
        if low is None or high is None:
            continue
        if low > high or (low == high and not may_equal):
            problems.append(
                f"{low_key.replace('_', ' ')} ({low}) is not below {high_key.replace('_', ' ')} "
                f"({high})."
            )
    return problems


def _check(parameter: Parameter, change: Change, settings: LabSettings) -> None:
    name = f"{parameter.id} ({parameter.key.replace('_', ' ')})"
    if settings.class_of(parameter.key) == "mandatory":
        raise ChangeError(f"{name} is a mandatory control. It cannot be changed here.")
    if not settings.changeable(parameter.key):
        raise ChangeError(f"{name} is not changed in the policy lab.")
    if parameter.status != "confirmed" or parameter.value is None:
        raise ChangeError(f"{name} has no value in use.")
    value = change.value
    if not value.is_finite() or value < 0:
        raise ChangeError(f"{name} needs a number of zero or more.")
    if parameter.unit == "ratio" and value > 1:
        raise ChangeError(f"{name} is a ratio: write 42% as 0.42.")
    if parameter.unit in WHOLE_UNITS and value != value.to_integral_value():
        raise ChangeError(f"{name} needs a whole number.")
    bounds = settings.bounds.get(parameter.key)
    if bounds is None:
        raise ChangeError(f"{name} has no lab limits set, so it cannot be tested.")
    if not bounds.min <= value <= bounds.max:
        low = value_shown(f"{bounds.min:f}", parameter.unit)
        high = value_shown(f"{bounds.max:f}", parameter.unit)
        raise ChangeError(f"{name} can be tested from {low} to {high} (a lab limit).")


def apply_changes(
    pack: PolicyPack, changes: Iterable[Change], on: date, settings: LabSettings | None = None
) -> PolicyPack:
    """The pack with these values. ``pack`` itself is never modified."""
    settings = settings or get_settings()
    by_id = {p.id: p for p in pack.parameters}
    wanted: dict[str, Decimal] = {}
    for change in changes:
        parameter = by_id.get(change.parameter_id)
        if parameter is None:
            raise ChangeError(f"There is no policy value {change.parameter_id}.")
        if change.parameter_id in wanted:
            raise ChangeError(f"{change.parameter_id} is changed twice.")
        _check(parameter, change, settings)
        if Decimal(parameter.value or "0") != change.value:
            wanted[change.parameter_id] = change.value
    if not wanted:
        return pack
    digest = hashlib.sha256(pack.content_hash.encode())
    for pid in sorted(wanted):
        digest.update(f"|{pid}={wanted[pid].normalize():f}".encode())
    variant = PolicyPack(
        version=f"{pack.version}~{digest.hexdigest()[:8]}",
        content_hash=digest.hexdigest(),
        parameters=tuple(
            p.model_copy(update={"value": f"{wanted[p.id]:f}"}) if p.id in wanted else p
            for p in pack.parameters
        ),
    )
    broken = set(order_problems(variant, on)) - set(order_problems(pack, on))
    if broken:
        raise ChangeError(" ".join(sorted(broken)))
    return variant


def value_shown(value: str | None, unit: str) -> str:
    return "not set" if value is None else engine.shown(value, unit)


def describe(
    pack: PolicyPack, changes: Iterable[Change], settings: LabSettings | None = None
) -> list[dict[str, Any]]:
    """Each change next to today's value, with what kind of value it is."""
    settings = settings or get_settings()
    by_id = {p.id: p for p in pack.parameters}
    rows = []
    for change in changes:
        p = by_id[change.parameter_id]
        rows.append(
            {
                "parameter_id": p.id,
                "key": p.key,
                "name": p.key.replace("_", " ").replace("dsr", "debt service ratio"),
                "unit": p.unit,
                "from": p.value,
                "to": f"{change.value:f}",
                "from_shown": value_shown(p.value, p.unit),
                "to_shown": value_shown(f"{change.value:f}", p.unit),
                "class": settings.class_of(p.key),
                "regional": p.id.startswith("POL-"),
                "reprices": p.key in settings.reprices,
                "source": p.source,
            }
        )
    return rows
