"""Candidate changes: made and tested by code, ranked by applications newly within limits.

A candidate is kept only when every guard passes. The values the settings mark "tighten_only" are
never loosened, and nothing mandatory is in the search at all.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.services.policy_lab import variants
from app.services.policy_lab.engine import (
    PASSING,
    Comparison,
    lent_rows,
    period_view,
    run_policy,
)
from app.services.policy_lab.variants import Change


@dataclass(frozen=True)
class _Tried:
    changes: tuple[Change, ...]
    keys: frozenset[str]
    result: dict[str, Any]

    @property
    def newly(self) -> int:
        return int(self.result["movement"]["newly_within"])

    @property
    def net(self) -> int:
        return self.newly - int(self.result["movement"]["no_longer_within"])

    @property
    def bad_rate(self) -> Decimal:
        value = self.result["risk"]["estimated_bad_rate"]["value"]
        return Decimal(1) if value is None else Decimal(value)

    @property
    def passes(self) -> bool:
        return all(g["state"] in PASSING for g in self.result["guards"])


def _single_steps(comparison: Comparison, on: date) -> Iterable[tuple[str, str, Change]]:
    for key, search in comparison.settings.search.items():
        parameter = comparison.champion.parameter(key, on)
        if parameter is None or parameter.value is None:
            continue
        if not comparison.settings.changeable(key):
            continue
        today = Decimal(parameter.value)
        towards = 1 if search.loosen == "up" else -1
        for step in range(1, search.steps + 1):
            move = search.step * step * towards
            if not search.tighten_only:
                yield "loosen", key, Change(parameter.id, today + move)
            yield "tighten", key, Change(parameter.id, today - move)


def _try(
    comparison: Comparison, on: date, changes: tuple[Change, ...], keys: set[str]
) -> _Tried | None:
    try:
        pack = variants.apply_changes(comparison.champion, changes, on, comparison.settings)
    except variants.ChangeError:
        return None
    rows = run_policy(pack, comparison.records)
    result = comparison.evaluate(pack, rows, lent_rows(pack, comparison.records, rows))
    return _Tried(changes, frozenset(keys), result)


def _best(tried: list[_Tried], limit: int, per_value: int = 2) -> list[_Tried]:
    chosen: list[_Tried] = []
    for item in tried:
        if sum(1 for c in chosen if c.keys == item.keys) < per_value:
            chosen.append(item)
        if len(chosen) == limit:
            break
    return chosen


def signature(changes: Iterable[Change]) -> str:
    return "|".join(sorted(f"{c.parameter_id}={c.value.normalize():f}" for c in changes))


def search(
    comparison: Comparison, on: date, not_accepted: set[str] | None = None
) -> dict[str, Any]:
    """Candidates are found on the earlier period and then checked on the later one."""
    settings = comparison.settings
    held = comparison.periods
    later = None
    if held is not None:
        cut, _, comparison, _, later = held
    loosened: list[_Tried] = []
    tightened: list[_Tried] = []
    for direction, key, change in _single_steps(comparison, on):
        item = _try(comparison, on, (change,), {key})
        if item is not None:
            (loosened if direction == "loosen" else tightened).append(item)

    pairs: list[_Tried] = []
    up = _best(
        sorted((t for t in loosened if t.net > 0), key=lambda t: -t.net), settings.search_pairs
    )
    down = _best(sorted(tightened, key=lambda t: (t.bad_rate, -t.net)), settings.search_pairs)
    for first in up:
        for second in down:
            if first.keys & second.keys:
                continue
            item = _try(
                comparison, on, (*first.changes, *second.changes), set(first.keys | second.keys)
            )
            if item is not None:
                pairs.append(item)

    everything = [*loosened, *tightened, *pairs]
    useful = sorted(
        (t for t in everything if t.net > 0), key=lambda t: (-t.net, t.bad_rate, len(t.changes))
    )
    passing = _best([t for t in useful if t.passes], settings.suggestions_shown)
    failing = _best([t for t in useful if not t.passes], settings.failures_shown, per_value=1)

    looser = {change for item in loosened for change in item.changes}

    def view(number: int, item: _Tried) -> dict[str, Any]:
        rows = variants.describe(comparison.champion, item.changes, settings)
        for row, change in zip(rows, item.changes, strict=True):
            row["direction"] = "looser" if change in looser else "tighter"
        checked = None
        if later is not None:
            pack = variants.apply_changes(later.champion, item.changes, on, settings)
            ran = run_policy(pack, later.records)
            result = later.evaluate(pack, ran, lent_rows(pack, later.records, ran))
            checked = period_view(result)
            states = {g["title"]: g["state"] in PASSING for g in result["guards"]}
            checked["passes"] = all(states.values())
            checked["differs"] = [
                g["title"]
                for g in item.result["guards"]
                if (g["state"] in PASSING) != states[g["title"]]
            ]
        return {
            "id": f"C-{number:02d}",
            "later": checked,
            "changes": rows,
            "passes": item.passes,
            "newly_within": item.newly,
            "no_longer_within": item.result["movement"]["no_longer_within"],
            "repriced": item.result["movement"]["repriced"],
            "within_rate": item.result["within_rate"]["value"],
            "within_rate_shown": item.result["within_rate"]["shown"],
            "estimated_bad_rate": item.result["risk"]["estimated_bad_rate"]["value"],
            "estimated_bad_rate_shown": item.result["risk"]["estimated_bad_rate"]["shown"],
            "guards": [
                {"id": g["id"], "title": g["title"], "state": g["state"], "effect": g["effect"]}
                for g in item.result["guards"]
            ],
            "regional": any(r["regional"] for r in rows),
            "not_accepted_before": signature(item.changes) in (not_accepted or set()),
        }

    return {
        "periods": None
        if held is None
        else {"cut": cut.isoformat(), "searched": len(held[1]), "checked": len(held[3])},
        "tried": len(everything),
        "candidates": [view(n, t) for n, t in enumerate([*passing, *failing], start=1)],
        "today": {
            "within_rate": comparison.champion_summary()["within_rate"]["value"],
            "within_rate_shown": comparison.champion_summary()["within_rate"]["shown"],
            "estimated_bad_rate": comparison.risk["estimated_bad_rate"]["value"],
            "estimated_bad_rate_shown": comparison.risk["estimated_bad_rate"]["shown"],
        },
    }
