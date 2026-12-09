"""The impact report: every table and figure is written by code from one backtest scenario."""

from __future__ import annotations

from typing import Any

from app.services.policy_lab import engine
from app.services.policy_lab.analysis import RULES

# (metric ID, label, where it is in a scenario result)
METRICS = (
    ("M-01", "Within limits", ("within_rate",)),
    ("M-02", "No exceptions found", ("no_exceptions_rate",)),
    ("M-03", "For review", ("review_rate",)),
    ("M-04", "Needs an exception", ("exception_rate",)),
    ("M-05", "Outside policy", ("outside_rate",)),
    ("M-06", "Cannot check", ("cannot_check_rate",)),
    ("M-07", "Requested amounts within limits", ("lending_volume",)),
    ("M-08", "Total unsecured borrowing after the loans", ("unsecured_exposure",)),
    ("M-09", "Middle debt service ratio", ("median_debt_ratio",)),
    ("M-10", "Middle money left a month", ("median_money_left",)),
    ("M-11", "Needing a second person", ("second_review_count",)),
    ("M-12", "Observed bad rate", ("risk", "observed_bad_rate")),
    ("M-13", "Estimated bad rate", ("risk", "estimated_bad_rate")),
)
MOVEMENT = (
    ("M-14", "Newly within limits", "newly_within"),
    ("M-15", "No longer within limits", "no_longer_within"),
    ("M-16", "Applications priced differently", "repriced"),
)
GUARD_WORDS = {
    "within": "Within the guard",
    "broken": "Guard broken",
    "not_enough_evidence": "Not enough evidence",
    "existing_breach": "Already over the limit, not made worse",
}


shown = engine.shown


def metric_rows(champion: dict[str, Any], challenger: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for metric_id, label, path in METRICS:
        today, proposed = champion, challenger
        for part in path:
            today, proposed = today[part], proposed[part]
        rows.append(
            {
                "id": metric_id,
                "label": label,
                "today": shown(today["value"], today["unit"]),
                "proposed": shown(proposed["value"], proposed["unit"]),
                "working": proposed["working"],
            }
        )
    for metric_id, label, key in MOVEMENT:
        rows.append(
            {
                "id": metric_id,
                "label": label,
                "today": "0",
                "proposed": f"{challenger['movement'][key]:,}",
                "working": "applications whose result differs from today's",
            }
        )
    return rows


def rule_rows(champion: dict[str, Any], challenger: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for rule in sorted({*champion["rules"], *challenger["rules"]}):
        today = sum(v for k, v in champion["rules"].get(rule, {}).items() if k != "review")
        after = sum(v for k, v in challenger["rules"].get(rule, {}).items() if k != "review")
        if today or after:
            title = RULES.get(rule, (rule, ()))[0]
            rows.append({"rule_id": rule, "title": title, "today": today, "proposed": after})
    return rows


def limitations(
    synthetic: bool,
    changes: list[dict[str, Any]],
    different_terms: int = 0,
    periods: dict[str, Any] | None = None,
) -> list[str]:
    found = [engine.LIMITS_NOTE]
    if synthetic:
        found.insert(0, engine.SYNTHETIC_NOTE)
    if different_terms:
        found.append(
            f"{different_terms:,} past loans were booked on another amount or term than asked. "
            "Their repayment results count only for the terms they were booked on."
        )
    if periods is None:
        found.append("The data is too short to check the change on a later period.")
    elif synthetic:
        found.append(
            "The synthetic formula does not change over time, so the earlier and later periods "
            "show the method and the size of chance, not whether a real result would last."
        )
    if any(c["regional"] for c in changes):
        found.append(
            "At least one value comes from the regional policy (v0.9). Changing it needs a change "
            "to the regional policy, not only the Barbados addendum."
        )
    if any(c["reprices"] for c in changes):
        found.append("At least one value also changes the interest rate of some applications.")
    found.append("This report does not change the policy and is not an outcome on any application.")
    return found


def build(
    changes: list[dict[str, Any]],
    champion: dict[str, Any],
    challenger: dict[str, Any],
    dataset: dict[str, Any],
) -> dict[str, Any]:
    return {
        "dataset": dataset,
        "changes": changes,
        "metrics": metric_rows(champion, challenger),
        "rules": rule_rows(champion, challenger),
        "movement": challenger["movement"],
        "segments": {
            "today": champion["segments"],
            "proposed": challenger["segments"],
        },
        "guards": [{**g, "words": GUARD_WORDS[g["state"]]} for g in challenger["guards"]],
        "periods": challenger.get("periods"),
        "limitations": limitations(
            dataset["source"] == "synthetic",
            changes,
            int(champion["different_terms_count"]["value"]),
            challenger.get("periods"),
        ),
    }
