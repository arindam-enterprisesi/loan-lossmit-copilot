"""What the loss mitigation agents may read about a case (research R8 and R9).

All three tools read stored results and write nothing. The hardship profile comes back as
categories, confirmation state and line IDs only: the borrower's words, their stated wording and
the timeline never reach an agent that has no need of them (Feature Design 7.7).
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.db.enums import AnalysisFeature, Role, WaterfallOption
from app.db.models import AnalysisRun
from app.llm.tasks import clean_text
from app.rag.case_facts import facts_for_case
from app.services import case_events, hardship_runs
from app.services import hardship as hardship_service
from app.services import reports as report_service
from app.services.case_facts import load_case_documents

NO_RULES = "the investor's rules have not run for this case"
NO_PROFILE = "the hardship letter has not been read for this case"


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def newest_recommendation_run(
    session: AsyncSession, case_id: uuid.UUID
) -> AnalysisRun | None:
    run: AnalysisRun | None = await session.scalar(
        sa.select(AnalysisRun)
        .where(
            AnalysisRun.case_id == case_id,
            AnalysisRun.feature == AnalysisFeature.LM_RECOMMENDATION,
        )
        .order_by(AnalysisRun.started_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    return run


async def stored_waterfall(ctx: ToolContext) -> tuple[AnalysisRun, list[Any]]:
    """The newest recommendation run of the case and its options, in waterfall order."""
    async with ctx.lock:
        run = await newest_recommendation_run(ctx.session, ctx.case_id)
        if run is None:
            raise ToolError(NO_RULES)
        view = await report_service.load_waterfall_view(ctx.session, run)
    if not view.options:
        raise ToolError(NO_RULES)
    return run, view.options


class WaterfallOptionArgs(BaseModel):
    option: Literal[
        "repayment_plan",
        "forbearance",
        "payment_deferral",
        "loan_modification",
        "short_sale",
        "deed_in_lieu",
    ] = Field(description="One option of the investor's waterfall.")


async def get_waterfall_option(ctx: ToolContext, args: WaterfallOptionArgs) -> ToolOutput:
    _, options = await stored_waterfall(ctx)
    found = next((o for o in options if o.option == WaterfallOption(args.option)), None)
    if found is None:
        raise ToolError("the investor's rule set does not list that option")
    status, original = found.status.value, found.original_status.value
    head = f"option {found.order_no}: {args.option} | status {status}"
    if original != status:
        head += f" (the rules alone found {original}; a person overrode a condition)"
    lines = [head]
    conditions: list[dict[str, Any]] = []
    passages: list[str] = []
    for c in found.conditions:
        held = c.get("override")
        values = {str(k): str(v) for k, v in (c.get("values") or {}).items()}
        row = {
            "id": c.get("id"),
            "label": c.get("label"),
            "status": held["status"] if held else c.get("status"),
            "values": values,
            "passage_id": c.get("passage_id"),
            "note": c.get("note"),
            "overridden": bool(held),
        }
        conditions.append(row)
        if row["passage_id"]:
            passages.append(str(row["passage_id"]))
        shown = ", ".join(f"{k} {v}" for k, v in values.items()) or "-"
        line = (
            f"- {row['id']} | {row['label']} | {row['status']} | values: {shown} | "
            f"passage {row['passage_id']}"
        )
        if row["note"]:
            line += f" | {row['note']}"
        lines.append(line)
    refs = [str(c["id"]) for c in conditions] + passages
    return ToolOutput(
        text="\n".join(clean_text(line) for line in lines),
        data={"option": args.option, "status": status, "conditions": conditions},
        summary=f"{args.option}: {status}, {len(conditions)} conditions",
        evidence_refs=tuple(dict.fromkeys(refs)),
    )


def hardship_categories(profile: Any) -> dict[str, Any]:
    """The profile as categories and line IDs. No quote, stated wording or timeline."""
    reasons = [
        {
            "category": item.get("category"),
            "financial_effect": item.get("financial_effect"),
            "primary": position == 0,
            "lines": list(item.get("lines") or []),
        }
        for position, item in enumerate([profile.primary_reason, *(profile.reasons or [])])
    ]
    values = hardship_service.effective_values(profile)
    items = {
        name: {
            "value": values[name][0],
            "confirmed": values[name][1],
            "lines": list(getattr(profile, name).get("lines") or []),
        }
        for name in ("onset", "duration", "intent")
    }
    return {"reasons": reasons, "primary_reason_confirmed": values["primary_reason"][1], **items}


def hardship_lines(data: dict[str, Any]) -> list[str]:
    """``hardship_categories`` as the lines an agent reads."""

    def cited(lines: list[str]) -> str:
        return ", ".join(lines) or "none"

    def state(confirmed: bool) -> str:
        return "confirmed by a person" if confirmed else "not confirmed"

    out = [
        f"- {'primary' if r['primary'] else 'other'} reason: {r['category']} | financial effect: "
        f"{r['financial_effect']} | lines {cited(r['lines'])}"
        for r in data["reasons"]
    ]
    out.append(f"- primary reason: {state(data['primary_reason_confirmed'])}")
    for name in ("onset", "duration", "intent"):
        item = data[name]
        label = "onset month" if name == "onset" else name
        out.append(
            f"- {label}: {item['value'] or 'not stated'} | {state(item['confirmed'])} | "
            f"lines {cited(item['lines'])}"
        )
    return [clean_text(line) for line in out]


async def get_hardship_profile(ctx: ToolContext, args: NoArgs) -> ToolOutput:
    async with ctx.lock:
        view = await hardship_runs.latest(ctx.session, ctx.case_id)
    if view is None:
        raise ToolError(NO_PROFILE)
    data = hardship_categories(view.profile)
    lines = [line for r in data["reasons"] for line in r["lines"]]
    lines += [line for name in ("onset", "duration", "intent") for line in data[name]["lines"]]
    categories = ", ".join(str(r["category"]) for r in data["reasons"])
    return ToolOutput(
        text="\n".join(hardship_lines(data)),
        data=data,
        summary=clean_text(f"hardship profile: {categories}"),
        evidence_refs=tuple(dict.fromkeys([str(view.profile.id), *lines])),
    )


async def get_case_facts(ctx: ToolContext, args: NoArgs) -> ToolOutput:
    async with ctx.lock:
        facts = await facts_for_case(ctx.session, Role.LOSS_MITIGATION, ctx.case_id)
        documents = await load_case_documents(ctx.session, ctx.case_id)
        recorded = await case_events.current_values(ctx.session, ctx.case_id)
    facts = [
        *facts,
        *(
            f"Date recorded by a person, {kind.value.replace('_', ' ')}: "
            f"{event.event_date.isoformat()}."
            for kind, event in recorded.items()
        ),
    ]
    cleaned = [clean_text(fact) for fact in facts]
    return ToolOutput(
        text="\n".join(f"- {fact}" for fact in cleaned),
        data={"facts": cleaned},
        summary=f"{len(cleaned)} case facts",
        evidence_refs=tuple(str(d.id) for d in documents),
    )


GET_WATERFALL_OPTION = Tool(
    "get_waterfall_option",
    "Read what the investor's rules recorded for one option of the waterfall: its status, each "
    "condition with the values compared, and the passage each condition cites. Use it before you "
    "write about an option. It returns stored results only and changes nothing. It does not open "
    "a passage: use get_passage for that, and only a passage you opened may be cited.",
    WaterfallOptionArgs,
    get_waterfall_option,
)
GET_HARDSHIP_PROFILE = Tool(
    "get_hardship_profile",
    "Read the hardship profile of the case as categories: the reasons and their financial "
    "effect, the onset month, the expected duration, the intention for the property, whether a "
    "person confirmed each, and the letter line IDs they came from. It returns no words from "
    "the letter. It takes no arguments.",
    NoArgs,
    get_hardship_profile,
)
GET_CASE_FACTS = Tool(
    "get_case_facts",
    "Read short factual statements about the case: its reference and date, the documents "
    "received with their dates, the checklist items that are not satisfied and any recorded "
    "dates. Use it to decide which provisions may apply and which facts a person should check. "
    "It draws no conclusion. It takes no arguments.",
    NoArgs,
    get_case_facts,
)
