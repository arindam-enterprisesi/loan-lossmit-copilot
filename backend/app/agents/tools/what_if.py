"""The what-if tools: try a change and see how the stored figures would move.

``what_if`` is for an asset analysis (Feature Design 3.6): the stored ratios with changes tried.
``rules_what_if`` is for loss mitigation (research R10): the same rules engine that wrote the
waterfall, run on the case's stored inputs with what was asked replaced. A judgement the scenario
assumes counts as confirmed inside the scenario only, and people's overrides are not applied (the
result names the ones it left out).

All arithmetic is the service's, in code, with its working (rule 1); the model only chooses which
changes to try. Nothing is stored and nothing is decided: the result is a scenario beside the
stored figures, never a replacement for them. Every figure comes back with its working. The
figures a tool computes are returned in ``ToolOutput.numbers``, so the middleware adds them to the
run's computed numbers and the figure check lets the report cite them.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field, model_validator

from app.agents.common.dossier import shown
from app.agents.tools import lm as lm_tools
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolError, ToolOutput
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.services import asset_runs, recommendation_runs
from app.services.assets import WhatIfChanges
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.rules_config import RULE_SETS_DIR, LoadedRuleSet, load_rule_set
from app.services.rules_engine import Fact, Judgement, RulesOutcome, evaluate

# --- what_if: the stored asset analysis, with changes tried -------------------------------------


class WhatIfArgs(BaseModel):
    property_value: Decimal | None = Field(
        default=None, gt=0, description="Another property value."
    )
    loan_amount: Decimal | None = Field(default=None, gt=0, description="Another loan amount.")
    proposed_housing_payment: Decimal | None = Field(
        default=None, ge=0, description="Another monthly housing payment."
    )
    funds_to_close: Decimal | None = Field(default=None, ge=0, description="Other funds to close.")
    monthly_income: Decimal | None = Field(
        default=None, gt=0, description="Another monthly income."
    )
    drop_obligations: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Creditors whose payment is taken out of the monthly obligations (for example "
        "a debt paid off), by name as it appears on the credit report.",
    )
    extra_obligation_monthly: Decimal | None = Field(
        default=None, ge=0, description="A monthly payment added to the obligations."
    )


@tool("what_if", args_schema=WhatIfArgs, response_format="content_and_artifact")
async def what_if(
    runtime: ToolRuntime[ToolContext],
    property_value: Decimal | None = None,
    loan_amount: Decimal | None = None,
    proposed_housing_payment: Decimal | None = None,
    funds_to_close: Decimal | None = None,
    monthly_income: Decimal | None = None,
    drop_obligations: list[str] | None = None,
    extra_obligation_monthly: Decimal | None = None,
) -> tuple[str, ToolOutput]:
    """
    Recompute the stored asset analysis's ratios with one or more changes tried.

    The ratios are DTI, LTV and the front-end ratio, plus the funds shortfall; try a smaller
    loan, another income or a debt paid off. Use it when a finding turns on a figure and the
    reader would want to see how that figure would move; try only changes that relate to the
    finding. At least one change is required, and each call is one scenario, so combine changes
    that belong together. It returns every recomputed figure with its working and a what_if
    reference to cite; repeat a figure exactly as returned and never work one out yourself. It
    fails if the case has no finished asset analysis, and it reports any creditor name that
    matched no counted obligation. Nothing is stored or decided: it shows how the stored figures
    would move.
    """
    ctx = runtime.context
    changes = WhatIfChanges(
        property_value=property_value,
        loan_amount=loan_amount,
        proposed_housing_payment=proposed_housing_payment,
        funds_to_close=funds_to_close,
        monthly_income=monthly_income,
        drop_obligations=tuple(drop_obligations or ()),
        extra_obligation_monthly=extra_obligation_monthly,
    )
    if not changes.changed():
        raise ToolError(
            "give at least one change to try, for example loan_amount or drop_obligations"
        )
    async with ctx.lock:
        result = await asset_runs.what_if(ctx.session, ctx.case_id, changes)
    if result is None:
        raise ToolError(
            "no finished asset analysis for this case, so there is nothing to recompute"
        )
    number = next(ctx.scenario_numbers)
    figures = {c.name: (shown(c.value, c.unit), c.unit, c.working) for c in result.calcs}
    changed = ", ".join(f"{k}={v}" for k, v in result.changed.items())
    lines = [clean_text(f"Scenario {number}, what if {changed}:")]
    lines += [
        clean_text(f"- what_if.{number}.{name} | {value} | {working}")
        for name, (value, _, working) in figures.items()
    ]
    if result.unmatched:
        lines.append(clean_text(f"matched no counted obligation: {', '.join(result.unmatched)}"))
    return "\n".join(lines), ToolOutput(
        data={
            "scenario": number,
            "changed": result.changed,
            "figures": {
                name: {"value": value, "unit": unit, "working": working}
                for name, (value, unit, working) in figures.items()
            },
            "unmatched": result.unmatched,
        },
        summary=clean_text(f"scenario {number}: what if {changed}"),
        evidence_refs=tuple(f"what_if.{number}.{name}" for name in figures),
        numbers=frozenset(
            numbers_in(*(f"{value} {working}" for value, _, working in figures.values()))
        ),
    )


# --- rules_what_if: the investor's rules, with something changed ---------------------------------

_ASKED = ("duration", "intent", "monthly_surplus", "gross_monthly_income")


class RulesWhatIfArgs(BaseModel):
    duration: Literal["temporary", "long_term", "unknown"] | None = Field(
        default=None, description="Another expected duration of the hardship."
    )
    intent: Literal["keep", "sell", "unsure"] | None = Field(
        default=None, description="Another intention for the property."
    )
    monthly_surplus: Decimal | None = Field(
        default=None,
        description="Another monthly surplus (negative for a deficit), as a decimal string.",
    )
    gross_monthly_income: Decimal | None = Field(
        default=None, gt=0, description="Another documented gross monthly income, as a string."
    )

    @model_validator(mode="after")
    def _something_changes(self) -> RulesWhatIfArgs:
        if all(getattr(self, name) is None for name in _ASKED):
            raise ValueError("give at least one of " + ", ".join(_ASKED))
        return self


def _rule_set(name: str | None, directory: Path = RULE_SETS_DIR) -> LoadedRuleSet:
    """The rule set file with the name the recommendation run recorded."""
    for path in sorted(directory.glob("*.yaml")):
        loaded = load_rule_set(path.stem, directory)
        if loaded.config.name == name:
            return loaded
    raise ToolError("the rule set of the case's recommendation is no longer configured")


def _figures(outcome: RulesOutcome) -> dict[str, dict[str, str]]:
    return {
        c.name: {"value": shown(c.value, c.unit), "unit": c.unit, "working": c.working}
        for c in outcome.calcs
    }


def _rules_what_if_audit(args: dict[str, Any]) -> dict[str, Any]:
    """What changed: the arguments that were given, amounts as strings."""
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in args.items() if v is not None}


@tool("rules_what_if", args_schema=RulesWhatIfArgs, response_format="content_and_artifact")
async def rules_what_if(
    runtime: ToolRuntime[ToolContext],
    duration: Literal["temporary", "long_term", "unknown"] | None = None,
    intent: Literal["keep", "sell", "unsure"] | None = None,
    monthly_surplus: Decimal | None = None,
    gross_monthly_income: Decimal | None = None,
) -> tuple[str, ToolOutput]:
    """
    Run the investor's own rules again with something changed.

    You can change the expected duration of the hardship, the intention for the property, the
    monthly surplus or the documented gross monthly income. At least one change is required and
    each call is one scenario. It returns every option's status and every figure with its
    working and a what_if reference, all hypothetical: say so whenever you repeat one. People's
    overrides are not applied and the result names those it left out. Nothing is stored and
    nothing about the case changes. Never invent an amount or work one out yourself.
    """
    ctx = runtime.context
    run, _ = await lm_tools.stored_waterfall(ctx)
    recorded = (run.config_versions or {}).get("rule_set") or {}
    loaded = _rule_set(recorded.get("name"))
    async with ctx.lock:
        inputs = await recommendation_runs.gather_inputs(ctx.session, ctx.case_id, loaded.config)
        overrides = await recommendation_runs.carried_overrides(ctx.session, ctx.case_id)
    changes: dict[str, Any] = {}
    changed: dict[str, str] = {}
    for name, judged in (("duration", duration), ("intent", intent)):
        if judged is not None:
            changes[name], changed[name] = Judgement(judged, True), judged
    for name, target, amount in (
        ("monthly_surplus", "surplus", monthly_surplus),
        ("gross_monthly_income", "gross_monthly_income", gross_monthly_income),
    ):
        if amount is not None:
            changes[target], changed[name] = Fact(amount), str(amount)
    outcome = evaluate(loaded.config, replace(inputs, **changes))

    number = next(ctx.scenario_numbers)
    label = get_pipeline_config().config.hypothetical_label
    figures = _figures(outcome)
    # An option's status in the scenario is a result too: it can be cited like a figure.
    cited = figures | {
        o.option: {
            "value": o.status,
            "unit": "status",
            "working": "; ".join(f"{c['id']}: {c['status']}" for c in o.conditions),
        }
        for o in outcome.options
    }
    statuses = {o.option: o.status for o in outcome.options}
    left_out = sorted(overrides)
    asked = ", ".join(f"{k}={v}" for k, v in changed.items())
    lines = [
        f"Scenario {number} ({label}), what if {asked}, under {loaded.config.name}:",
        "A ref is the what_if name at the start of a line, copied exactly. A condition has no ref "
        "of its own: give its option's ref.",
    ]
    numbers: list[str] = list(changed.values())
    for option in outcome.options:
        lines.append(f"- what_if.{number}.{option.option} | {label} status {option.status}")
        for c in option.conditions:
            values = ", ".join(f"{k} {v}" for k, v in (c.get("values") or {}).items())
            if values:
                lines.append(
                    f"  - {label} {c['id']}: {c['status']} | {values} "
                    f"(ref what_if.{number}.{option.option})"
                )
                numbers += [str(v) for v in c["values"].values()]
    for name, figure in figures.items():
        lines.append(f"- what_if.{number}.{name} | {label} {figure['value']} | {figure['working']}")
        numbers.append(f"{figure['value']} {figure['working']}")
    if left_out:
        lines.append(
            "People's overrides are not applied in a scenario. Left out: " + ", ".join(left_out)
        )
    refs = [f"what_if.{number}.{name}" for name in cited]
    return "\n".join(clean_text(line) for line in lines), ToolOutput(
        data={
            "scenario": number,
            "label": label,
            "rule_set": loaded.config.name,
            "rule_set_version": loaded.config.version,
            "changed": changed,
            "statuses": statuses,
            "figures": cited,
            "overrides_not_applied": left_out,
        },
        summary=clean_text(f"{label} scenario {number}: what if {asked}"),
        evidence_refs=tuple(refs),
        numbers=frozenset(numbers_in(*numbers)),
    )


rules_what_if.metadata = {"audit": _rules_what_if_audit}  # the trail keeps what changed
