"""Synthetic past applications, in the same CSV shape as a real import. Fixed seed.

Each group of applications is built to sit at a known place against today's policy: the rules
engine is asked for the instalment, then debts and costs are set to land there. Repayment results
come from the formula in ``_bad_probability``, so what a backtest finds is what was put in.
"""

from __future__ import annotations

import csv
import io
import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.db.enums import CheckResult
from app.services import personal_loan as pl
from app.services.credit_policy import PolicyPack
from app.services.policy_lab.csv_data import CHECK_COLUMNS, COLUMNS
from app.services.policy_lab.engine import BLOCKING
from app.services.policy_lab.settings import LabSettings, get_settings

# Applications per 2,700. Other sizes are scaled from these; the rest are clean.
MIX = (
    ("ratio_for_review", 180),
    ("ratio_only", 225),
    ("exposure_only", 200),
    ("ratio_too_high", 100),
    ("money_left", 150),
    ("score_below", 125),
    ("score_elevated", 135),
    ("amount_over", 50),
    ("term_over", 50),
    ("enhanced", 110),
    ("thin_file", 55),
    ("arrears", 55),
    ("check_issue", 40),
    ("check_missing", 40),
    ("broken", 14),
)
# Loans made outside today's limits, per 2,700 applications.
OUTSIDE_LOANS = {"ratio_only": 30, "exposure_only": 30}
# Loans made on a smaller amount than asked for, per 2,700 applications.
REVISED_LOANS = {"ratio_only": 25, "exposure_only": 25, "amount_over": 15}
REVISED_AMOUNT = 0.6  # the share of the request that was lent
LENT_WITHIN = 0.88
FULL_SIZE = 2700


def _money(value: float) -> Decimal:
    return Decimal(round(value)).quantize(Decimal("1"))


def _date_of_birth(rng: random.Random, applied: date, age: int) -> date:
    return date(applied.year - age, rng.randint(1, 12), rng.randint(1, 28)) - timedelta(days=366)


def _build(
    rng: random.Random, pack: PolicyPack, category: str, applied: date
) -> tuple[pl.Inputs, dict[str, str]]:
    kind = category
    gross = _money(rng.uniform(5000, 11000))
    amount = _money(rng.uniform(3000, 22000))
    term = rng.choice((24, 36, 48, 60, 60, 72, 84))
    age = rng.randint(23, 52)
    score: int | None = rng.randint(662, 815)
    ratio = rng.uniform(0.16, 0.345)
    left = rng.uniform(450, 2200)
    multiple = rng.uniform(1.0, 5.6)
    employment, resident, pep, purpose = "permanent", True, False, "home_improvement"
    months_employed = rng.randint(14, 180)
    worst_days = 0
    checks = {column: CheckResult.CLEAR.value for column, _ in CHECK_COLUMNS}
    checks["identity_check"] = checks["fraud_check"] = CheckResult.CLEAR.value

    if kind == "ratio_for_review":
        ratio = rng.uniform(0.352, 0.398)
    elif kind == "ratio_only":
        ratio = rng.uniform(0.402, 0.448)
    elif kind == "exposure_only":
        multiple = rng.uniform(6.05, 7.4)
    elif kind == "ratio_too_high":
        ratio = rng.uniform(0.46, 0.56)
    elif kind == "money_left":
        left = rng.uniform(-150, 295)
    elif kind == "score_below":
        score = rng.randint(520, 599)
    elif kind == "score_elevated":
        score = rng.randint(600, 659)
    elif kind == "amount_over":
        gross, amount = _money(rng.uniform(10000, 15000)), _money(rng.uniform(30500, 42000))
        term = rng.choice((60, 72, 84))
    elif kind == "term_over":
        term = rng.choice((96, 120))
    elif kind == "thin_file":
        score = None
    elif kind == "arrears":
        worst_days = rng.randint(60, 89)
    elif kind == "enhanced":
        which = rng.choice(("pep", "non_resident", "temporary", "consolidation", "retirement"))
        if which == "pep":
            pep = True
        elif which == "non_resident":
            resident = False
        elif which == "temporary":
            employment = "temporary"
        elif which == "consolidation":
            purpose = "debt_consolidation"
        else:
            age, term = rng.randint(62, 64), rng.choice((60, 72, 84))
    if purpose != "debt_consolidation":
        purpose = rng.choice(("home_improvement", "vehicle", "education", "medical", "other"))

    household = rng.choice((1, 1, 2, 2, 3, 4))
    inputs = pl.Inputs(
        reference_date=applied,
        amount=amount,
        term_months=term,
        purpose=purpose,
        date_of_birth=_date_of_birth(rng, applied, age),
        resident=resident,
        employment_type=employment,
        months_employed=months_employed,
        household_size=household,
        gross_income=gross,
        net_income=_money(float(gross) * rng.uniform(0.76, 0.84)),
        housing_cost=Decimal(0),
        debt_payments=Decimal(0),
        credit_score=score,
        worst_days_past_due=worst_days,
        politically_exposed=pep,
    )

    # Ask the engine for the instalment, then set debts and costs to land on the target.
    for _ in range(12):
        result = pl.evaluate(pack, inputs)
        instalment = result.instalment or Decimal(0)
        debts = _money(ratio * float(inputs.gross_income or 0) - float(instalment))
        living = result.figure("living_costs_used") or Decimal(0)
        housing = _money(
            float((inputs.net_income or 0) - max(debts, Decimal(0)) - instalment - living) - left
        )
        if debts >= 0 and housing >= 0:
            break
        if debts < 0 and (inputs.amount or 0) > 2000 and kind != "amount_over":
            inputs = replace(inputs, amount=_money(float(inputs.amount or 0) * 0.75))
        else:
            higher = _money(float(inputs.gross_income or 0) * 1.15)
            inputs = replace(inputs, gross_income=higher, net_income=_money(float(higher) * 0.8))
    balance = _money(multiple * float(inputs.net_income or 0) - float(inputs.amount or 0))
    inputs = replace(
        inputs,
        debt_payments=max(debts, Decimal(0)),
        housing_cost=max(housing, Decimal(0)),
        unsecured_balance=max(balance, Decimal(0)),
    )
    if kind == "check_issue":
        checks[rng.choice(list(checks))] = CheckResult.ISSUE_FOUND.value
    elif kind == "check_missing":
        checks[rng.choice(list(checks))] = ""
    return inputs, checks


def _smaller(inputs: pl.Inputs) -> pl.Inputs:
    return replace(inputs, amount=_money(float(inputs.amount or 0) * REVISED_AMOUNT))


def _within(pack: PolicyPack, inputs: pl.Inputs) -> bool:
    """Revised terms are only made where they bring the loan within today's limits."""
    return not any(r.status in BLOCKING for r in pl.evaluate(pack, inputs).results)


def _bad_probability(inputs: pl.Inputs, category: str) -> float:
    score = inputs.credit_score
    if score is None:
        chance = 0.035
    elif score >= 720:
        chance = 0.012
    elif score >= 660:
        chance = 0.025
    elif score >= 600:
        chance = 0.060
    else:
        chance = 0.120
    chance += 0.020 if category == "ratio_only" else 0
    chance += 0.010 if category == "exposure_only" else 0
    chance += 0.050 if category == "arrears" else 0
    chance += 0.020 if (inputs.months_employed or 99) < 12 else 0
    return chance


def _cells(inputs: pl.Inputs, checks: dict[str, str]) -> dict[str, Any]:
    def yes(value: bool | None) -> str:
        return "" if value is None else ("yes" if value else "no")

    data = inputs.to_json()
    cells = {c: data.get(c) for c in COLUMNS if c in data}
    cells["application_date"] = data["reference_date"]
    cells["resident"] = yes(inputs.resident)
    cells["politically_exposed"] = yes(inputs.politically_exposed)
    return {**cells, **checks}


def generate(
    pack: PolicyPack,
    settings: LabSettings | None = None,
    rows: int | None = None,
    seed: int | None = None,
) -> str:
    settings = settings or get_settings()
    config = settings.synthetic
    rows = rows or config.rows
    rng = random.Random(config.seed if seed is None else seed)
    categories = [name for name, count in MIX for _ in range(round(count * rows / FULL_SIZE))]
    categories += ["clean"] * (rows - len(categories))
    rng.shuffle(categories)
    lend_outside = {k: round(v * rows / FULL_SIZE) for k, v in OUTSIDE_LOANS.items()}
    lend_revised = {k: round(v * rows / FULL_SIZE) for k, v in REVISED_LOANS.items()}
    # Bad loans are spread by running total, so a small group is not all good by chance.
    owed: dict[str, float] = {}
    span = (config.last_date - config.first_date).days

    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for number, category in enumerate(categories, start=1):
        applied = config.first_date + timedelta(days=rng.randint(0, span))
        inputs, checks = _build(rng, pack, category, applied)
        cells = _cells(inputs, checks)
        cells["reference"] = f"SYN-{number:05d}"

        booked = revised = False
        if lend_outside.get(category, 0) > 0:
            lend_outside[category] -= 1
            booked = True
        elif lend_revised.get(category, 0) > 0 and _within(pack, _smaller(inputs)):
            lend_revised[category] -= 1
            booked = revised = True
        elif category in (
            "clean",
            "ratio_for_review",
            "score_elevated",
            "enhanced",
            "thin_file",
            "arrears",
        ):
            booked = rng.random() < LENT_WITHIN
        if booked:
            outcome = "proceed"
        else:
            outcome = rng.choice(("do_not_proceed", "do_not_proceed", "do_not_proceed", "refer"))
        cells["recorded_outcome"] = outcome
        cells["booked"] = "yes" if booked else "no"
        if booked:
            seen = config.observed_on
            months = (seen.year - applied.year) * 12 + seen.month - applied.month
            # A revised loan is smaller, so it carries none of the request's extra risk.
            kind = "revised" if revised else category
            lent = _smaller(inputs).amount if revised else inputs.amount
            group = kind if kind in OUTSIDE_LOANS else "within"
            owed[group] = owed.get(group, 0.5) + _bad_probability(inputs, kind)
            bad = owed[group] >= 1
            if bad:
                owed[group] -= 1
            cells.update(
                booked_amount=str(lent),
                booked_term_months=inputs.term_months,
                months_on_book=months,
                worst_days_past_due_12m=rng.randint(90, 180)
                if bad
                else rng.choice((0, 0, 0, 0, 0, 0, 15, 30, 45)),
                loss_amount=str(_money(float(lent or 0) * 0.4)) if bad else "0",
            )
        if category == "broken":
            fault = rng.choice(("amount", "net", "duplicate", "repayment"))
            if fault == "amount":
                cells["amount"] = ""
            elif fault == "net":
                cells["net_income"] = str(_money(float(inputs.gross_income or 0) * 1.2))
            elif fault == "duplicate":
                cells["reference"] = "SYN-00001"
                cells["amount"] = ""
            else:
                cells["months_on_book"] = 6
        writer.writerow(cells)
    return out.getvalue()
