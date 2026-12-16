"""What the loss mitigation agents may read about a case (research R8, R9 and R11).

The tools read stored results and write nothing. The hardship profile comes back as categories,
confirmation state and line IDs only: the borrower's words, their stated wording and the timeline
never reach an agent that has no need of them (Feature Design 7.7).

``check_option_claims`` asks: does a sentence give an option a status the rules did not? It may say
the conditions are met when they are not, or that the rules never reached an option they did check.
The status a reader sees is written by code. This check is the second line: it reads wording for a
configured "met" phrase beside the name of an option the rules did not mark met. It is a phrase
check, so an unusual paraphrase can pass it; the Critic reads the same text.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import sqlalchemy as sa
from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolError, ToolOutput
from app.db.enums import AnalysisFeature, Role, WaterfallOption, WaterfallStatus
from app.db.models import AnalysisRun
from app.llm.tasks import clean_text
from app.rag.case_facts import facts_for_case
from app.services import case_events, hardship_runs
from app.services import hardship as hardship_service
from app.services import reports as report_service
from app.services.case_facts import load_case_documents
from app.services.lm_pipeline_config import OptionClaims, get_pipeline_config

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

NO_RULES = "the investor's rules have not run for this case"
NO_PROFILE = "the hardship letter has not been read for this case"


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


OptionName = Literal[
    "repayment_plan",
    "forbearance",
    "payment_deferral",
    "loan_modification",
    "short_sale",
    "deed_in_lieu",
]


class WaterfallOptionArgs(BaseModel):
    option: OptionName = Field(description="One option of the investor's waterfall.")


@tool(
    "get_waterfall_option", args_schema=WaterfallOptionArgs, response_format="content_and_artifact"
)
async def get_waterfall_option(
    option: OptionName,
    runtime: ToolRuntime[ToolContext],
) -> tuple[str, ToolOutput]:
    """
    Read what the investor's rules recorded for one option of the waterfall.

    It returns the option's status, each condition with the values compared, and the passage
    each condition cites. Use it before you write about an option. It returns stored results only
    and changes nothing. It does not open a passage: use get_passage for that, and only a passage
    you opened may be cited.
    """
    _, options = await stored_waterfall(runtime.context)
    found = next((o for o in options if o.option == WaterfallOption(option)), None)
    if found is None:
        raise ToolError("the investor's rule set does not list that option")
    status, original = found.status.value, found.original_status.value
    head = f"option {found.order_no}: {option} | status {status}"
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
    return "\n".join(clean_text(line) for line in lines), ToolOutput(
        data={"option": option, "status": status, "conditions": conditions},
        summary=f"{option}: {status}, {len(conditions)} conditions",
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


@tool("get_hardship_profile", response_format="content_and_artifact")
async def get_hardship_profile(runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    Read the hardship profile of the case as categories.

    It covers the reasons and their financial effect, the onset month, the expected duration, the
    intention for the property, whether a person confirmed each, and the letter line IDs they
    came from. It returns no words from the letter. It takes no arguments.
    """
    ctx = runtime.context
    async with ctx.lock:
        view = await hardship_runs.latest(ctx.session, ctx.case_id)
    if view is None:
        raise ToolError(NO_PROFILE)
    data = hardship_categories(view.profile)
    lines = [line for r in data["reasons"] for line in r["lines"]]
    lines += [line for name in ("onset", "duration", "intent") for line in data[name]["lines"]]
    categories = ", ".join(str(r["category"]) for r in data["reasons"])
    return "\n".join(hardship_lines(data)), ToolOutput(
        data=data,
        summary=clean_text(f"hardship profile: {categories}"),
        evidence_refs=tuple(dict.fromkeys([str(view.profile.id), *lines])),
    )


@tool("get_case_facts", response_format="content_and_artifact")
async def get_case_facts(runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    Read short factual statements about the case.

    They give its reference and date, the documents received with their dates, the checklist
    items that are not satisfied and any recorded dates. Use it to decide which provisions may
    apply and which facts a person should check. It draws no conclusion. It takes no arguments.
    """
    ctx = runtime.context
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
    return "\n".join(f"- {fact}" for fact in cleaned), ToolOutput(
        data={"facts": cleaned},
        summary=f"{len(cleaned)} case facts",
        evidence_refs=tuple(str(d.id) for d in documents),
    )


# --- check_option_claims: does a sentence give an option a status the rules did not? ---------


@dataclass(frozen=True)
class Claim:
    sentence: str
    options: tuple[str, ...]  # the options named that the sentence is wrong about


def _phrases(phrases: Iterable[str]) -> re.Pattern[str]:
    # Longest first, so "does not meet" is taken before anything inside it.
    ordered = sorted((p.lower() for p in phrases), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(p) for p in ordered) + r")\b")


def option_claims(
    text: str, statuses: Mapping[str, str], settings: OptionClaims, own_option: str | None = None
) -> list[Claim]:
    """The sentences pairing a "met" phrase with an option not marked met. ``own_option`` is the
    option the text is about, which counts as named in every sentence of it."""
    met, negations = _phrases(settings.met_phrases), _phrases(settings.negations)
    names = {option: _phrases(found) for option, found in settings.names.items()}
    claims: list[Claim] = []
    for sentence in (s.strip() for s in _SENTENCE.split(text)):
        lowered = " ".join(sentence.lower().split())
        if not met.search(negations.sub(" ", lowered)):
            continue
        named = [own_option] if own_option else []
        named += [option for option, pattern in names.items() if pattern.search(lowered)]
        unmet = tuple(
            o for o in dict.fromkeys(named) if statuses.get(o) != WaterfallStatus.MET.value
        )
        if unmet:
            claims.append(Claim(sentence, unmet))
    return claims


def not_reached_claims(
    text: str,
    statuses: Mapping[str, str],
    settings: OptionClaims,
    hypothetical_label: str,
    own_option: str | None = None,
) -> list[Claim]:
    """The sentences saying "not reached" while naming only options the rules did check. One that
    also names an option the rules did not reach may well be about that one, and is left alone; so
    is a what-if sentence, which says it is hypothetical."""
    phrases = _phrases(settings.not_reached_phrases)
    names = {option: _phrases(found) for option, found in settings.names.items()}
    claims: list[Claim] = []
    for sentence in (s.strip() for s in _SENTENCE.split(text)):
        lowered = " ".join(sentence.lower().split())
        if hypothetical_label.lower() in lowered or not phrases.search(lowered):
            continue
        worded = lowered.replace("_", " ")  # a code such as repayment_plan names its option too
        named = [own_option] if own_option else []
        named += [option for option, pattern in names.items() if pattern.search(worded)]
        unique = tuple(dict.fromkeys(named))
        unreached = (None, WaterfallStatus.NOT_REACHED.value)  # unknown, or truly not reached
        if unique and all(statuses.get(o) not in unreached for o in unique):
            claims.append(Claim(sentence, unique))
    return claims


class CheckOptionClaimsArgs(BaseModel):
    text: str = Field(min_length=1, max_length=8000, description="The wording to check.")


def _check_option_claims_audit(args: dict[str, Any]) -> dict[str, Any]:
    # The text is the draft's, so it can carry case text: the trail keeps its length only.
    return {"length": len(str(args.get("text", "")))}


@tool(
    "check_option_claims", args_schema=CheckOptionClaimsArgs, response_format="content_and_artifact"
)
async def check_option_claims(
    text: str, runtime: ToolRuntime[ToolContext]
) -> tuple[str, ToolOutput]:
    """
    Check a piece of the draft's wording for a status the investor's rules did not give.

    It finds a sentence that says an option's conditions are met when the rules did not mark that
    option met, or that the rules did not reach an option they did check. Pass just the text to
    check, up to 8000 characters. It returns the sentences it found, or says there are none. It
    only reports: put the fix in your own answer. It finds the usual wordings, so read the text
    yourself as well.
    """
    _, options = await stored_waterfall(runtime.context)
    statuses = {o.option.value: o.status.value for o in options}
    config = get_pipeline_config().config
    met = option_claims(text, statuses, config.option_claims)
    unreached = not_reached_claims(text, statuses, config.option_claims, config.hypothetical_label)
    data = {
        key: [{"sentence": c.sentence, "options": list(c.options)} for c in found]
        for key, found in (("claims", met), ("not_reached", unreached))
    }
    if not met and not unreached:
        return "no sentence gives an option a status the rules did not", ToolOutput(
            data=data,
            summary="clean",
        )
    lines = [
        f"- claims conditions are met for {', '.join(c.options)}, which the rules did not mark "
        f"met: {c.sentence}"
        for c in met
    ]
    lines += [
        f"- says not reached of {', '.join(c.options)}, which the rules checked (say met or "
        f"not met, as the waterfall does): {c.sentence}"
        for c in unreached
    ]
    wrong = [*met, *unreached]
    named = tuple(dict.fromkeys(o for c in wrong for o in c.options))
    return "\n".join(clean_text(line) for line in lines), ToolOutput(
        data=data,
        summary=f"{len(wrong)} unsupported claims about {', '.join(named)}",
        evidence_refs=named,
    )


check_option_claims.metadata = {"audit": _check_option_claims_audit}
