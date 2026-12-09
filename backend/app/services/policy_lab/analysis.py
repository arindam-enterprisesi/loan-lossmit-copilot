"""Where today's policy stops applications. Every finding is computed and has an ID to cite."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import combinations
from typing import Any

from app.services.policy_lab import engine, variants
from app.services.policy_lab.engine import Comparison

# Rule ID -> (title, the policy values behind it)
RULES: dict[str, tuple[str, tuple[str, ...]]] = {
    "R-AGE": ("Minimum age", ("age_min",)),
    "R-AMOUNT-MIN": ("Smallest loan amount", ("amount_min",)),
    "R-AMOUNT-MAX": ("Largest loan amount", ("amount_max",)),
    "R-TERM-MIN": ("Shortest term", ("term_min_months",)),
    "R-TERM-MAX": ("Longest term", ("term_max_months",)),
    "R-DSR": (
        "Total debt service ratio",
        ("dsr_target_max", "dsr_exception_above", "dsr_prohibited_above"),
    ),
    "R-STRESS": ("Debt service ratio at the stress rate", ("stress_add_on", "country_stress_rate")),
    "R-RESIDUAL": ("Money left each month", ("residual_income_min", "living_cost_per_member")),
    "R-EXPOSURE": ("Unsecured borrowing", ("unsecured_net_multiple",)),
    "R-SCORE": ("Credit score", ("score_standard_from", "score_elevated_from")),
    "R-ARREARS": ("Recent arrears", ("arrears_days",)),
    "R-TENURE": ("Time with employer", ("short_tenure_months",)),
    "R-SETTLE": ("Debts paid off by this loan", ()),
    "R-PEP": ("Enhanced review: politically exposed", ()),
    "R-NON-RESIDENT": ("Enhanced review: not resident", ()),
    "R-TEMPORARY": ("Enhanced review: temporary or probation", ()),
    "R-NOT-SALARIED": ("Enhanced review: not salaried", ()),
    "R-CONSOLIDATION": ("Enhanced review: debt consolidation", ()),
    "R-RETIREMENT": ("Enhanced review: runs past pensionable age", ("pensionable_age",)),
    "R-DOC-PAYSLIP": ("Payslip is recent", ("payslip_max_age_days",)),
    "R-DOC-ADDRESS": ("Proof of address is recent", ("address_max_age_days",)),
    "R-DOC-LETTER": ("Job letter is recent", ("job_letter_max_age_days",)),
    "R-DOC-STATEMENT": ("Bank statement is recent", ("statement_max_age_days",)),
    "R-ID-EXPIRY": ("Identity document is in date", ()),
    "R-SANCTIONS": ("Sanctions and AML screening", ()),
    "R-EMPLOYER": ("Employer verification", ()),
    "R-EXISTING": ("Existing borrowing with the bank", ()),
    "R-MISSING": ("Information missing", ()),
    "R-RATE": ("Interest rate", ()),
    **{rule: (title, ()) for rule, title in engine.GATE_TITLES.items()},
}


def title(rule_id: str) -> str:
    return RULES.get(rule_id, (rule_id, ()))[0]


def _near(comparison: Comparison, index: int, rule: str) -> bool:
    """Whether the file missed this limit by only a little."""
    settings = comparison.settings.near_miss
    record, row = comparison.records[index], comparison.rows[index]
    i = record.inputs

    def value(key: str) -> Decimal | None:
        return comparison.champion.value(key, i.reference_date)

    over = 1 + settings.share
    if rule == "R-DSR":
        line = value("dsr_exception_above")
        return (
            line is not None and row.debt_ratio is not None and line < row.debt_ratio <= line * over
        )
    if rule == "R-EXPOSURE":
        multiple = value("unsecured_net_multiple")
        if multiple is None or row.exposure is None or not row.net_income:
            return False
        return row.exposure <= row.net_income * multiple * over
    if rule == "R-RESIDUAL":
        minimum = value("residual_income_min")
        return (
            minimum is not None
            and row.money_left is not None
            and row.money_left >= minimum * (1 - settings.share)
        )
    if rule == "R-SCORE":
        floor = value("score_elevated_from")
        return (
            floor is not None
            and i.credit_score is not None
            and i.credit_score >= floor - settings.score_points
        )
    if rule == "R-AMOUNT-MAX":
        limit = value("amount_max")
        return limit is not None and i.amount is not None and i.amount <= limit * over
    if rule == "R-TERM-MAX":
        limit = value("term_max_months")
        return limit is not None and i.term_months is not None and i.term_months <= limit * over
    return False


class _Findings:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, kind: str, text: str, count: int, whole: int, rules: Sequence[str] = ()) -> None:
        self.items.append(
            {
                "id": f"F-{len(self.items) + 1:02d}",
                "kind": kind,
                "text": text,
                "count": count,
                "of": whole,
                "share": engine.share(count, whole, "applications")["value"],
                "rule_ids": list(rules),
                "parameter_keys": [k for r in rules for k in RULES.get(r, ("", ()))[1]],
            }
        )


def consistency(comparison: Comparison, on: date) -> list[dict[str, Any]]:
    settings, champion = comparison.settings, comparison.champion
    notes: list[dict[str, Any]] = []
    for key in settings.unused:
        if (p := champion.parameter(key, on)) is not None:
            notes.append(
                {
                    "kind": "unused",
                    "parameter_ids": [p.id],
                    "text": f"{p.id} ({key.replace('_', ' ')}) is in the policy but no check "
                    "reads it.",
                }
            )
    for key, text in (
        ("dsr_target_max", "only moves files between 'No exceptions found' and 'For review'"),
        ("officer_exposure_max", "only changes which files need a second person"),
    ):
        if (p := champion.parameter(key, on)) is not None:
            notes.append(
                {
                    "kind": "no_limit_effect",
                    "parameter_ids": [p.id],
                    "text": f"{p.id} ({key.replace('_', ' ')}) {text}.",
                }
            )
    notes += [
        {"kind": "order", "parameter_ids": [], "text": problem}
        for problem in variants.order_problems(champion, on)
    ]
    return notes


def analyse(comparison: Comparison, on: date) -> dict[str, Any]:
    records, rows = comparison.records, comparison.rows
    total = len(rows)
    found = _Findings()
    blocked = [i for i, row in enumerate(rows) if not row.within]

    reasons = Counter(r for i in blocked for r in rows[i].reasons)
    for rule, count in reasons.most_common(6):
        found.add(
            "reason",
            f"{title(rule)} ({rule}) keeps {count:,} applications out of limits.",
            count,
            total,
            [rule],
        )

    only = Counter(rows[i].reasons[0] for i in blocked if len(rows[i].reasons) == 1)
    for rule, count in only.most_common(5):
        found.add(
            "only_reason",
            f"{count:,} applications are out of limits only because of {title(rule)} ({rule}).",
            count,
            total,
            [rule],
        )

    near = Counter(
        rows[i].reasons[0]
        for i in blocked
        if len(rows[i].reasons) == 1 and _near(comparison, i, rows[i].reasons[0])
    )
    for rule, count in near.most_common(4):
        found.add(
            "near_miss",
            f"{count:,} of those blocked only by {title(rule)} ({rule}) missed the limit "
            "by a little.",
            count,
            only[rule],
            [rule],
        )

    pairs = Counter(pair for i in blocked for pair in combinations(sorted(set(rows[i].reasons)), 2))
    for (first, second), count in pairs.most_common(3):
        found.add(
            "together",
            f"{title(first)} ({first}) and {title(second)} ({second}) stop the same "
            f"{count:,} applications.",
            count,
            len(blocked),
            [first, second],
        )

    for outcome, words in (("do_not_proceed", "Do not proceed"), ("refer", "Refer")):
        chosen = [i for i, r in enumerate(records) if r.outcome == outcome]
        counts = Counter(r for i in chosen for r in rows[i].reasons)
        for rule, count in counts.most_common(2):
            found.add(
                "past_decision",
                f"Among the {len(chosen):,} files where a person recorded {words}, "
                f"{count:,} break {title(rule)} ({rule}).",
                count,
                len(chosen),
                [rule],
            )
        within = sum(1 for i in chosen if rows[i].within)
        if within:
            found.add(
                "judgment",
                f"A person recorded {words} on {within:,} applications that today's rules "
                "show as within limits.",
                within,
                len(chosen),
            )

    lent_outside = len(comparison.evidence.outside_loans)
    if lent_outside:
        found.add(
            "lent_outside",
            f"{lent_outside:,} past loans were made although today's rules show them out "
            "of limits.",
            lent_outside,
            sum(1 for r in records if r.booked),
        )

    affordability = {"R-DSR", "R-RESIDUAL"}
    longer = tried = 0
    for i in blocked:
        i_inputs = records[i].inputs
        longest = comparison.champion.value("term_max_months", i_inputs.reference_date)
        if not rows[i].reasons or not set(rows[i].reasons) <= affordability or longest is None:
            continue
        if i_inputs.term_months is None or i_inputs.term_months >= longest:
            continue
        tried += 1
        stretched = replace(records[i], inputs=replace(i_inputs, term_months=int(longest)))
        longer += engine.assess(comparison.champion, stretched).within
    if longer:
        found.add(
            "longer_term",
            f"{longer:,} applications stopped only on affordability would be within limits "
            "over the longest term. They would pay more interest.",
            longer,
            tried,
            ["R-DSR", "R-RESIDUAL"],
        )

    return {
        "findings": found.items,
        "consistency": consistency(comparison, on),
        "rule_titles": {rule: title(rule) for rule in reasons},
    }
