"""What the investor's rules would find with something changed (research R10).

The same rules engine that wrote the waterfall, run on the case's stored inputs with what was
asked replaced. A judgement the scenario assumes counts as confirmed inside the scenario only.
People's overrides are not applied, and the result names the ones it left out. Nothing is stored:
every figure comes back with its working and the word hypothetical (rules 1, 2 and 3).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agents.dossier import shown
from app.agents.tools import lm as lm_tools
from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.services import recommendation_runs
from app.services.lm_pipeline_config import get_pipeline_config
from app.services.rules_config import RULE_SETS_DIR, LoadedRuleSet, load_rule_set
from app.services.rules_engine import Fact, Judgement, RulesOutcome, evaluate

_ASKED = ("duration", "intent", "monthly_surplus", "gross_monthly_income")


class RulesWhatIfArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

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


async def rules_what_if(ctx: ToolContext, args: RulesWhatIfArgs) -> ToolOutput:
    run, _ = await lm_tools.stored_waterfall(ctx)
    recorded = (run.config_versions or {}).get("rule_set") or {}
    loaded = _rule_set(recorded.get("name"))
    async with ctx.lock:
        inputs = await recommendation_runs.gather_inputs(ctx.session, ctx.case_id, loaded.config)
        overrides = await recommendation_runs.carried_overrides(ctx.session, ctx.case_id)
    changes: dict[str, Any] = {}
    changed: dict[str, str] = {}
    for name in ("duration", "intent"):
        value = getattr(args, name)
        if value is not None:
            changes[name], changed[name] = Judgement(value, True), value
    for name, target in (
        ("monthly_surplus", "surplus"),
        ("gross_monthly_income", "gross_monthly_income"),
    ):
        amount = getattr(args, name)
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
    return ToolOutput(
        text="\n".join(clean_text(line) for line in lines),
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


RULES_WHAT_IF = Tool(
    "rules_what_if",
    "Run the investor's own rules again with something changed: the expected duration of the "
    "hardship, the intention for the property, the monthly surplus or the documented gross "
    "monthly income. At least one change is required and each call is one scenario. It returns "
    "every option's status and every figure with its working and a what_if reference, all "
    "hypothetical: say so whenever you repeat one. People's overrides are not applied and the "
    "result names those it left out. Nothing is stored and nothing about the case changes. "
    "Never invent an amount or work one out yourself.",
    RulesWhatIfArgs,
    rules_what_if,
    audit_args=lambda args: args.model_dump(mode="json", exclude_none=True),  # what changed
)
