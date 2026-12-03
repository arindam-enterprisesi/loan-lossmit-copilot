"""The what-if tool: the stored asset analysis's ratios with changes tried (Feature Design 3.6).

All arithmetic is the service's, in code, with its working (rule 1); the model only chooses which
changes to try. Nothing is stored and nothing is decided: the result is a scenario beside the
stored figures, never a replacement for them. The figures it computes are added to the run's
computed numbers so the figure check lets the report cite them.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field

from app.agents.dossier import shown
from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.llm.checks import numbers_in
from app.llm.tasks import clean_text
from app.services import asset_runs
from app.services.assets import WhatIfChanges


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


async def what_if(ctx: ToolContext, args: WhatIfArgs) -> ToolOutput:
    changes = WhatIfChanges(
        property_value=args.property_value,
        loan_amount=args.loan_amount,
        proposed_housing_payment=args.proposed_housing_payment,
        funds_to_close=args.funds_to_close,
        monthly_income=args.monthly_income,
        drop_obligations=tuple(args.drop_obligations),
        extra_obligation_monthly=args.extra_obligation_monthly,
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
    ctx.scenarios += 1
    number = ctx.scenarios
    figures = {c.name: (shown(c.value, c.unit), c.unit, c.working) for c in result.calcs}
    changed = ", ".join(f"{k}={v}" for k, v in result.changed.items())
    lines = [clean_text(f"Scenario {number}, what if {changed}:")]
    lines += [
        clean_text(f"- what_if.{number}.{name} | {value} | {working}")
        for name, (value, _, working) in figures.items()
    ]
    if result.unmatched:
        lines.append(clean_text(f"matched no counted obligation: {', '.join(result.unmatched)}"))
    return ToolOutput(
        text="\n".join(lines),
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


WHAT_IF = Tool(
    "what_if",
    "Recompute the stored asset analysis's ratios (DTI, LTV, front-end ratio) and funds shortfall "
    "with one or more changes tried, such as a smaller loan, another income or a debt paid off. "
    "Use it when a finding turns on a figure and the reader would want to see how that figure "
    "would move; try only changes that relate to the finding. At least one change is required, "
    "and each call is one scenario, so combine changes that belong together. It returns every "
    "recomputed figure with its working and a what_if reference to cite; repeat a figure exactly "
    "as returned and never work one out yourself. It fails if the case has no finished asset "
    "analysis, and it reports any creditor name that matched no counted obligation. Nothing is "
    "stored or decided: it shows how the stored figures would move.",
    WhatIfArgs,
    what_if,
)
