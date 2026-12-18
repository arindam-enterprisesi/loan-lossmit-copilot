"""Personal loan affordability and policy checks (Barbados). Pure: no database, no model.

Code does all the arithmetic in ``Decimal`` and every figure keeps its working (CLAUDE.md
rule 1). The result says where each rule stands and which queue lane the file is in. It never
states or suggests an outcome: a person records that.

``evaluate`` serves the first assessment, every what-if scenario and later backtests, so it
takes everything it needs as arguments.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.db.enums import CheckKind, CheckResult, Lane
from app.services.credit_policy import PolicyPack, passages_for

CENT = Decimal("0.01")
SIX_PLACES = Decimal("0.000001")
ONE = Decimal(1)
HUNDRED = Decimal(100)
MONTHS = Decimal(12)
ZERO = Decimal(0)

# Rule statuses. "outside" and "exception" need a reviewed exception before an outcome of
# Proceed can be recorded; "prohibited" can never be overridden.
WITHIN, REVIEW, EXCEPTION = "within", "review", "exception"
OUTSIDE, PROHIBITED, CANNOT_CHECK = "outside", "prohibited", "cannot_check"
NEEDS_EXCEPTION = (EXCEPTION, OUTSIDE)
GRADES = ("low", "standard", "elevated")
# Recorded on every file. Other income is recorded only when the borrower declares some.
REQUIRED_CHECKS = (CheckKind.EMPLOYER, CheckKind.SANCTIONS_AML, CheckKind.EXISTING_EXPOSURE)


@dataclass(frozen=True)
class Inputs:
    """What the checks read. ``None`` means not known. Money is BBD a month unless said."""

    reference_date: date
    amount: Decimal | None = None
    term_months: int | None = None
    purpose: str | None = None
    date_of_birth: date | None = None
    resident: bool | None = None
    employment_type: str | None = None  # permanent|temporary|probation|self_employed|retired
    months_employed: int | None = None
    household_size: int | None = None
    gross_income: Decimal | None = None  # verified base pay
    variable_income: Decimal = ZERO  # verified overtime and bonus
    other_income: Decimal = ZERO  # tourism, seasonal, commission, remittance
    net_income: Decimal | None = None  # verified take-home
    housing_cost: Decimal | None = None
    living_costs: Decimal = ZERO  # declared
    debt_payments: Decimal | None = None
    unsecured_balance: Decimal = ZERO
    credit_score: int | None = None
    worst_days_past_due: int | None = None
    politically_exposed: bool = False
    rate_type: str = "fixed"
    missing: tuple[str, ...] = ()  # required documents or answers that are absent
    checks: tuple[tuple[str, str], ...] = ()  # (CheckKind, CheckResult) a person recorded
    # (kind of document, date on the newest one or None if it could not be read), per kind read
    document_dates: tuple[tuple[str, str | None], ...] = ()
    id_expires_on: date | None = None
    passport_undated: bool = False
    # Existing debts a person marked as paid off by this loan (debt consolidation only).
    settled_payments: Decimal = ZERO
    settled_balance: Decimal = ZERO
    settled_unsecured: Decimal = ZERO

    def to_json(self) -> dict[str, Any]:
        def plain(value: Any) -> Any:
            if isinstance(value, Decimal | date):
                return str(value)
            if isinstance(value, tuple):
                return [plain(v) for v in value]
            return value

        return {k: plain(v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class Figure:
    name: str
    value: Decimal
    unit: str  # bbd | ratio | percent | months
    working: str

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "value": str(self.value)}


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    title: str
    status: str
    detail: str
    clause: str
    value: str | None = None
    limit: str | None = None
    parameter_ids: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "parameter_ids": list(self.parameter_ids)}

    def to_view(self) -> dict[str, Any]:
        """For staff screens: with the text behind the clause. Not stored or sent to a model."""
        return {**self.to_json(), "passages": passages_for(self.clause)}


@dataclass(frozen=True)
class Evaluation:
    lane: Lane
    results: tuple[RuleResult, ...]
    figures: tuple[Figure, ...]
    grade: str
    annual_rate: Decimal | None
    instalment: Decimal | None
    total_repayable: Decimal | None
    second_review_reasons: tuple[str, ...] = ()
    pending_checks: tuple[str, ...] = field(default=())

    def figure(self, name: str) -> Decimal | None:
        return next((f.value for f in self.figures if f.name == name), None)

    @property
    def prohibited(self) -> tuple[RuleResult, ...]:
        return tuple(r for r in self.results if r.status == PROHIBITED)

    @property
    def needing_exception(self) -> tuple[RuleResult, ...]:
        return tuple(r for r in self.results if r.status in NEEDS_EXCEPTION)


def money(value: Decimal) -> str:
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):,}"


def percent(ratio: Decimal) -> str:
    return f"{(ratio * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)}%"


def monthly_instalment(amount: Decimal, annual_rate_percent: Decimal, months: int) -> Decimal:
    """Equal monthly instalments on a reducing balance, rounded half up to the cent."""
    if amount <= 0 or months <= 0:
        raise ValueError("amount and months must be positive")
    r = annual_rate_percent / HUNDRED / MONTHS
    raw = amount / months if r == 0 else amount * r / (ONE - (ONE + r) ** -months)
    return raw.quantize(CENT, rounding=ROUND_HALF_UP)


def debt_service_ratio(debt_payments: Decimal, instalment: Decimal, gross: Decimal) -> Decimal:
    return ((debt_payments + instalment) / gross).quantize(SIX_PLACES, rounding=ROUND_HALF_UP)


def age_on(born: date, on: date) -> int:
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _add_months(start: date, months: int) -> date:
    index = start.year * 12 + start.month - 1 + months
    return date(index // 12, index % 12 + 1, min(start.day, 28))


class _Run:
    def __init__(self, pack: PolicyPack, inputs: Inputs) -> None:
        self.pack, self.inputs = pack, inputs
        self.results: list[RuleResult] = []
        self.figures: list[Figure] = []

    def need(self, key: str) -> tuple[Decimal | None, str]:
        found = self.pack.parameter(key, self.inputs.reference_date)
        if found is None or found.value is None:
            return None, key
        return Decimal(found.value), found.id

    def add(self, rule_id: str, title: str, status: str, detail: str, clause: str,
            value: str | None = None, limit: str | None = None,
            ids: tuple[str, ...] = ()) -> None:  # fmt: skip
        self.results.append(RuleResult(rule_id, title, status, detail, clause, value, limit, ids))

    def cannot(self, rule_id: str, title: str, clause: str, what: str) -> None:
        self.add(rule_id, title, CANNOT_CHECK, f"Not available: {what}.", clause)

    def figure(self, name: str, value: Decimal, unit: str, working: str) -> Decimal:
        self.figures.append(Figure(name, value, unit, working))
        return value


def _consolidation(run: _Run, amount: Decimal) -> None:
    """The balance this loan pays off and how much more is owed afterwards. A monthly payment is
    not a balance, so both are named. Debts too large for the loan to pay off are not counted."""
    i = run.inputs
    fits = i.settled_balance <= amount
    paid = i.settled_balance if fits else ZERO
    if paid:
        working = (
            "balances of the debts this loan pays off; "
            f"their BBD {money(i.settled_payments)} a month of payments stops"
        )
    else:
        working = "no existing debt is counted as paid off by this loan"
    run.figure("balance_paid_off", paid, "bbd", working)
    run.figure("total_debt_rise", amount - paid, "bbd",
               f"{money(amount)} this loan - {money(paid)} of balances paid off")  # fmt: skip


def _grade(run: _Run) -> str:
    """The worst of score band, credit history and income stability (not the debt ratio, which
    depends on the instalment, which depends on the rate)."""
    i = run.inputs
    worst = 0
    low, _ = run.need("score_low_from")
    standard, _ = run.need("score_standard_from")
    if i.credit_score is None or low is None or standard is None or i.credit_score < standard:
        worst = 2
    elif i.credit_score < low:
        worst = 1
    days, _ = run.need("arrears_days")
    if days is not None and (i.worst_days_past_due or 0) >= days:
        worst = 2
    tenure, _ = run.need("short_tenure_months")
    if i.employment_type in ("temporary", "probation") or (
        tenure is not None and i.months_employed is not None and i.months_employed < tenure
    ):
        worst = 2
    return GRADES[worst]


def _applicant_rules(run: _Run) -> None:
    i = run.inputs
    age_min, pid = run.need("age_min")
    title = "Minimum age"
    if i.date_of_birth is None or age_min is None:
        run.cannot("R-AGE", title, "BB-02", "date of birth or minimum age")
    else:
        age = age_on(i.date_of_birth, i.reference_date)
        run.add("R-AGE", title, WITHIN if age >= age_min else PROHIBITED,
                f"Age {age}.", "BB-02", str(age), str(age_min), (pid,))  # fmt: skip

    for rule, title, key, value, unit_text, over in (
        ("R-AMOUNT-MIN", "Smallest loan amount", "amount_min", i.amount, "BBD", False),
        ("R-AMOUNT-MAX", "Largest loan amount", "amount_max", i.amount, "BBD", True),
        ("R-TERM-MIN", "Shortest term", "term_min_months", i.term_months, "months", False),
        ("R-TERM-MAX", "Longest term", "term_max_months", i.term_months, "months", True),
    ):
        limit, pid = run.need(key)
        clause = {"term_max_months": "v0.9 s9.3", "term_min_months": "BB-04"}.get(key, "BB-03")
        if value is None or limit is None:
            run.cannot(rule, title, clause, "the requested value or its limit")
            continue
        broken = value > limit if over else value < limit
        bad = PROHIBITED if key == "term_max_months" else EXCEPTION
        run.add(rule, title, bad if broken else WITHIN,
                f"{value} {unit_text} against a limit of {limit}.", clause,
                str(value), str(limit), (pid,))  # fmt: skip


def _dsr_status(run: _Run, rule: str, title: str, ratio: Decimal) -> None:
    target, t_id = run.need("dsr_target_max")
    exception, e_id = run.need("dsr_exception_above")
    ceiling, c_id = run.need("dsr_prohibited_above")
    clause = "v0.9 s8, s9.3, App A"
    if target is None or exception is None or ceiling is None:
        run.cannot(rule, title, clause, "the debt service limits")
        return
    if ratio > ceiling:
        status, detail = PROHIBITED, f"Above the {percent(ceiling)} ceiling."
    elif ratio > exception:
        status, detail = EXCEPTION, f"Above {percent(exception)}."
    elif ratio > target:
        status, detail = REVIEW, f"Above the {percent(target)} target."
    else:
        status, detail = WITHIN, f"At or below the {percent(target)} target."
    run.add(rule, title, status, detail, clause, percent(ratio), percent(target),
            (t_id, e_id, c_id))  # fmt: skip


def _affordability(run: _Run, rate: Decimal | None) -> tuple[Decimal | None, Decimal | None]:
    i = run.inputs
    instalment = total = None
    if rate is not None and i.amount is not None and i.amount > 0 and i.term_months:
        instalment = run.figure(
            "instalment", monthly_instalment(i.amount, rate, i.term_months), "bbd",
            f"{money(i.amount)} at {rate}% over {i.term_months} months",
        )  # fmt: skip
        total = run.figure(
            "total_repayable", instalment * i.term_months, "bbd",
            f"{money(instalment)} x {i.term_months}; fees and stamp duty not included",
        )  # fmt: skip
        run.figure("total_interest", total - i.amount, "bbd",
                   f"{money(total)} - {money(i.amount)}")  # fmt: skip

    variable_cut, _ = run.need("variable_income_reduction")
    other_cut, _ = run.need("other_income_reduction")
    gross = net = None
    if i.gross_income is not None and variable_cut is not None and other_cut is not None:
        counted = i.variable_income * (ONE - variable_cut) + i.other_income * (ONE - other_cut)
        extra = counted.quantize(CENT, rounding=ROUND_HALF_UP)
        gross = run.figure(
            "gross_income_used", i.gross_income + extra, "bbd",
            f"{money(i.gross_income)} + {money(i.variable_income)} less {percent(variable_cut)}"
            f" + {money(i.other_income)} less {percent(other_cut)}",
        )  # fmt: skip
        if i.net_income is not None:
            net = run.figure("net_income_used", i.net_income + extra, "bbd",
                             f"{money(i.net_income)} + {money(extra)}")  # fmt: skip

    # Debts this loan pays off stop being owed, but only if the loan is large enough to do it.
    debts, unsecured = i.debt_payments, i.unsecured_balance
    if i.settled_balance or i.settled_payments:
        if i.amount is not None and i.settled_balance > i.amount:
            run.add("R-SETTLE", "Debts paid off by this loan", REVIEW,
                    f"The debts marked add up to BBD {money(i.settled_balance)}, more than the "
                    "loan, so they are all still counted.", "v0.9 s9.3")  # fmt: skip
        else:
            unsecured = max(unsecured - i.settled_unsecured, ZERO)
            if debts is not None:
                debts = run.figure(
                    "debt_payments_counted", max(debts - i.settled_payments, ZERO), "bbd",
                    f"{money(debts)} - {money(i.settled_payments)} on debts this loan pays off",
                )  # fmt: skip

    if i.purpose == "debt_consolidation" and i.amount is not None:
        _consolidation(run, i.amount)

    title = "Total debt service ratio"
    if instalment is None or gross is None or gross <= 0 or debts is None:
        run.cannot("R-DSR", title, "v0.9 s8", "instalment, verified gross income or debts")
    else:
        ratio = run.figure(
            "debt_service_ratio", debt_service_ratio(debts, instalment, gross),
            "ratio", f"({money(debts)} + {money(instalment)}) / {money(gross)}",
        )  # fmt: skip
        _dsr_status(run, "R-DSR", title, ratio)
        if i.rate_type == "variable" and rate is not None and i.amount and i.term_months:
            add_on, _ = run.need("stress_add_on")
            country, _ = run.need("country_stress_rate")
            if add_on is None or country is None:
                run.cannot("R-STRESS", "Rate stress", "v0.9 s8", "the stress rates")
            else:
                stressed = max(rate + add_on, country)
                payment = monthly_instalment(i.amount, stressed, i.term_months)
                value = run.figure(
                    "stressed_ratio", debt_service_ratio(debts, payment, gross),
                    "ratio",
                    f"({money(debts)} + {money(payment)} at {stressed}%) / "
                    f"{money(gross)}",
                )  # fmt: skip
                _dsr_status(run, "R-STRESS", "Debt service ratio at the stress rate", value)

    per_member, m_id = run.need("living_cost_per_member")
    minimum, r_id = run.need("residual_income_min")
    title = "Money left each month"
    if (instalment is None or net is None or debts is None or i.housing_cost is None
            or i.household_size is None or per_member is None or minimum is None):  # fmt: skip
        run.cannot("R-RESIDUAL", title, "v0.9 s8, BB-07, BB-08",
                   "net income, costs, household size or the benchmarks")  # fmt: skip
    else:
        benchmark = per_member * i.household_size
        estimate = f"{money(per_member)} x {i.household_size}"
        source = (
            f"{money(i.living_costs)} declared by the borrower; not below the policy "
            f"estimate of {estimate}"
            if i.living_costs >= benchmark
            else f"policy estimate {estimate} used; the borrower declared {money(i.living_costs)}"
        )
        living = run.figure(
            "living_costs_used", max(benchmark, i.living_costs), "bbd", source
        )  # fmt: skip
        left = run.figure(
            "residual_income",
            net - debts - instalment - i.housing_cost - living, "bbd",
            f"{money(net)} - {money(debts)} - {money(instalment)} - "
            f"{money(i.housing_cost)} - {money(living)}",
        )  # fmt: skip
        run.add("R-RESIDUAL", title, WITHIN if left >= minimum else OUTSIDE,
                f"BBD {money(left)} left against a minimum of {money(minimum)}.",
                "v0.9 s8, BB-07, BB-08", money(left), money(minimum), (m_id, r_id))  # fmt: skip

    multiple, x_id = run.need("unsecured_net_multiple")
    title = "Unsecured borrowing"
    if i.amount is None or multiple is None or i.net_income is None:
        run.cannot("R-EXPOSURE", title, "v0.9 s9.3", "verified net income or the multiple")
    else:
        # After a payoff, what is left must not read as what was owed before the loan.
        cleared = i.unsecured_balance - unsecured
        owed = f"still owed after {money(cleared)} is paid off" if cleared else "already owed"
        exposure = run.figure("unsecured_exposure", unsecured + i.amount, "bbd",
                              f"{money(unsecured)} {owed} + {money(i.amount)} this loan: "
                              "the total including this loan")  # fmt: skip
        monthly = net if net is not None else i.net_income
        ceiling = monthly * multiple
        run.add("R-EXPOSURE", title, WITHIN if exposure <= ceiling else EXCEPTION,
                f"BBD {money(exposure)} in total including this loan, against a limit of "
                f"{money(ceiling)} "
                f"({multiple} x net monthly income of {money(monthly)}).",
                "v0.9 s9.3", money(exposure), money(ceiling),
                (x_id,))  # fmt: skip
    return instalment, total


def _history_rules(run: _Run) -> None:
    i = run.inputs
    standard, s_id = run.need("score_standard_from")
    floor, f_id = run.need("score_elevated_from")
    title = "Credit score"
    if standard is None or floor is None:
        run.cannot("R-SCORE", title, "BB-17", "the score bands")
    elif i.credit_score is None:
        run.add("R-SCORE", title, REVIEW, "No score: thin-file review.", "BB-17")
    else:
        status = OUTSIDE if i.credit_score < floor else (
            REVIEW if i.credit_score < standard else WITHIN
        )  # fmt: skip
        run.add("R-SCORE", title, status, f"Score {i.credit_score}.", "BB-17",
                str(i.credit_score), str(floor), (s_id, f_id))  # fmt: skip

    days, d_id = run.need("arrears_days")
    if days is not None and i.worst_days_past_due is not None and i.worst_days_past_due >= days:
        run.add("R-ARREARS", "Recent arrears", REVIEW,
                f"{i.worst_days_past_due} days past due: specialist review.", "BB-18",
                str(i.worst_days_past_due), str(days), (d_id,))  # fmt: skip
    tenure, t_id = run.need("short_tenure_months")
    if tenure is not None and i.months_employed is not None and i.months_employed < tenure:
        run.add("R-TENURE", "Time with employer", REVIEW,
                f"{i.months_employed} months with the employer.", "BB-15",
                str(i.months_employed), str(tenure), (t_id,))  # fmt: skip


def _enhanced_review(run: _Run) -> None:
    i = run.inputs
    triggers: list[tuple[str, str]] = []
    if i.politically_exposed:
        triggers.append(("R-PEP", "Politically exposed person declared."))
    if i.resident is False:
        triggers.append(("R-NON-RESIDENT", "Not resident in Barbados."))
    if i.employment_type in ("temporary", "probation"):
        triggers.append(("R-TEMPORARY", "Temporary or probationary employment."))
    if i.employment_type in ("self_employed", "retired"):
        triggers.append(("R-NOT-SALARIED", "Not salaried: outside the first version."))
    if i.purpose == "debt_consolidation":
        triggers.append(("R-CONSOLIDATION", "Debt consolidation."))
    pension, _ = run.need("pensionable_age")
    if pension is not None and i.date_of_birth is not None and i.term_months:
        end = _add_months(i.reference_date, i.term_months)
        if Decimal(age_on(i.date_of_birth, end)) >= pension:
            triggers.append(("R-RETIREMENT", "The loan runs past pensionable age."))
    for rule, detail in triggers:
        run.add(rule, "Enhanced review", REVIEW, detail, "v0.9 s6.2")


DOCUMENT_AGE = (  # kind, rule, title, parameter, what the borrower is asked for
    ("pay_stub", "R-DOC-PAYSLIP", "Payslip is recent", "payslip_max_age_days", "payslip"),
    ("proof_of_address", "R-DOC-ADDRESS", "Proof of address is recent",
     "address_max_age_days", "proof of address"),
    ("job_letter", "R-DOC-LETTER", "Job letter is recent",
     "job_letter_max_age_days", "job letter"),
    ("bank_statement", "R-DOC-STATEMENT", "Bank statement is recent",
     "statement_max_age_days", "bank statement"),
)  # fmt: skip


def _documents_in_date(run: _Run) -> None:
    """An old or expired document is as good as none: the rule it feeds cannot be checked. Ages
    are counted to the day the application was submitted."""
    i = run.inputs
    dates = dict(i.document_dates)
    for kind, rule, title, key, name in DOCUMENT_AGE:
        if kind not in dates:
            continue  # not read at all: already listed as missing
        limit, pid = run.need(key)
        if limit is None:
            run.cannot(rule, title, "BB-23", "the age limit")
            continue
        dated = dates[kind]
        if dated is None:
            run.cannot(rule, title, pid, f"the date on the {name}")
            continue
        age = (i.reference_date - date.fromisoformat(dated)).days
        when = "after the application was made" if age < 0 else f"{age} days before the application"
        run.add(rule, title, WITHIN if age <= limit else CANNOT_CHECK,
                f"The newest {name} is dated {dated}, {when}; the limit is {limit} days.",
                pid, str(age), str(limit), (pid,))  # fmt: skip
    if i.id_expires_on is not None:
        expired = i.id_expires_on < i.reference_date
        run.add("R-ID-EXPIRY", "Identity document is in date",
                CANNOT_CHECK if expired else WITHIN,
                f"It {'expired' if expired else 'expires'} on {i.id_expires_on}.",
                "completeness")  # fmt: skip
    elif i.passport_undated:
        run.add("R-ID-EXPIRY", "Identity document is in date", CANNOT_CHECK,
                "The expiry date on the passport could not be read.", "completeness")  # fmt: skip


def _person_checks(run: _Run) -> tuple[str, ...]:
    recorded = dict(run.inputs.checks)
    if recorded.get(CheckKind.SANCTIONS_AML) == CheckResult.ISSUE_FOUND:
        run.add("R-SANCTIONS", "Sanctions and AML screening", PROHIBITED,
                "A person recorded an issue.", "v0.9 s19")  # fmt: skip
    if recorded.get(CheckKind.EMPLOYER) == CheckResult.ISSUE_FOUND:
        run.add("R-EMPLOYER", "Employer verification", EXCEPTION,
                "A person recorded an issue.", "v0.9 s7")  # fmt: skip
    if recorded.get(CheckKind.EXISTING_EXPOSURE) == CheckResult.ISSUE_FOUND:
        run.add("R-EXISTING", "Existing borrowing with the bank", EXCEPTION,
                "A person recorded an issue.", "v0.9 s7")  # fmt: skip
    return tuple(k.value for k in REQUIRED_CHECKS if k not in recorded)


# The checks that move with the amount and the term.
TERMS_RULES = ("R-DSR", "R-STRESS", "R-RESIDUAL", "R-EXPOSURE")
NOT_WITHIN = frozenset({REVIEW, EXCEPTION, OUTSIDE, PROHIBITED})


@dataclass(frozen=True)
class SmallestLoan:
    """The smallest loan the policy allows, on the longest term it allows, and the checks that
    move with the amount and the term that are still not within policy on it."""

    inputs: Inputs
    evaluation: Evaluation
    still_not_within: tuple[RuleResult, ...]


def smallest_loan(pack: PolicyPack, inputs: Inputs) -> SmallestLoan | None:
    """Whether any amount or term could bring the affordability checks within policy.

    The instalment is smallest on the smallest amount and the longest term, so if a check is
    still not within policy there, no other choice of amount or term brings it within policy.
    ``still_not_within`` is empty when every such check passes. None when the policy does not
    give the two limits."""
    amount = pack.value("amount_min", inputs.reference_date)
    months = pack.value("term_max_months", inputs.reference_date)
    if amount is None or months is None:
        return None
    smallest = replace(inputs, amount=amount, term_months=int(months))
    evaluation = evaluate(pack, smallest)
    return SmallestLoan(
        smallest,
        evaluation,
        tuple(r for r in evaluation.results if r.rule_id in TERMS_RULES and r.status in NOT_WITHIN),
    )


def evaluate(pack: PolicyPack, inputs: Inputs) -> Evaluation:
    run = _Run(pack, inputs)
    grade = _grade(run)
    rate, rate_id = run.need(f"rate_{grade}")
    if rate is None:
        run.cannot("R-RATE", "Interest rate", "rate sheet", rate_id)
    else:
        run.figure(
            "annual_rate", rate, "percent",
            f"interest rate band: {grade}, rate sheet {rate_id}; sets the rate only, "
            "not the credit score result",
        )  # fmt: skip

    _applicant_rules(run)
    instalment, total = _affordability(run, rate)
    _history_rules(run)
    _enhanced_review(run)
    _documents_in_date(run)
    pending = _person_checks(run)
    for item in inputs.missing:
        run.add("R-MISSING", "Information missing", CANNOT_CHECK, item, "completeness")

    second: list[str] = []
    officer, _ = run.need("officer_exposure_max")
    exposure = next((f.value for f in run.figures if f.name == "unsecured_exposure"), None)
    if officer is not None and exposure is not None and exposure > officer:
        second.append("above_credit_officer_authority")

    statuses = {r.status for r in run.results}
    if CANNOT_CHECK in statuses:
        lane = Lane.INFORMATION_MISSING
    elif statuses & {PROHIBITED, OUTSIDE}:
        lane = Lane.OUTSIDE_POLICY
    elif statuses & {EXCEPTION, REVIEW}:
        lane = Lane.EXCEPTIONS_TO_REVIEW
    else:
        lane = Lane.NO_EXCEPTIONS_FOUND
    return Evaluation(
        lane=lane,
        results=tuple(run.results),
        figures=tuple(run.figures),
        grade=grade,
        annual_rate=rate,
        instalment=instalment,
        total_repayable=total,
        second_review_reasons=tuple(second),
        pending_checks=pending,
    )
