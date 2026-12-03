"""Does a sentence give an option a status the rules did not (research R11)? It may say the
conditions are met when they are not, or that the rules never reached an option they did check.

The status a reader sees is written by code. This check is the second line: it reads wording for
a configured "met" phrase beside the name of an option the rules did not mark met. It is a phrase
check, so an unusual paraphrase can pass it; the Critic reads the same text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel, Field

from app.agents.tools import lm as lm_tools
from app.agents.tools.base import Tool, ToolContext, ToolOutput
from app.db.enums import WaterfallStatus
from app.llm.tasks import clean_text
from app.services.lm_pipeline_config import OptionClaims, get_pipeline_config

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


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


async def check_option_claims(ctx: ToolContext, args: CheckOptionClaimsArgs) -> ToolOutput:
    _, options = await lm_tools.stored_waterfall(ctx)
    statuses = {o.option.value: o.status.value for o in options}
    config = get_pipeline_config().config
    met = option_claims(args.text, statuses, config.option_claims)
    unreached = not_reached_claims(
        args.text, statuses, config.option_claims, config.hypothetical_label
    )
    data = {
        key: [{"sentence": c.sentence, "options": list(c.options)} for c in found]
        for key, found in (("claims", met), ("not_reached", unreached))
    }
    if not met and not unreached:
        return ToolOutput(
            text="no sentence gives an option a status the rules did not",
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
    return ToolOutput(
        text="\n".join(clean_text(line) for line in lines),
        data=data,
        summary=f"{len(wrong)} unsupported claims about {', '.join(named)}",
        evidence_refs=named,
    )


CHECK_OPTION_CLAIMS = Tool(
    "check_option_claims",
    "Check a piece of the draft's wording for a sentence that says an option's conditions are "
    "met when the investor's rules did not mark that option met, or that the rules did not "
    "reach an option they did check. Pass just the text to check, up "
    "to 8000 characters. It returns the sentences it found, or says there are none. It only "
    "reports: put the fix in your own answer. It finds the usual wordings, so read the text "
    "yourself as well.",
    CheckOptionClaimsArgs,
    check_option_claims,
    audit_args=lambda args: {"length": len(args.text)},
)
