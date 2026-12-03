"""Does a sentence say an option's conditions are met when the rules did not (research R11)?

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
    options: tuple[str, ...]  # the options named that the rules did not mark met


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


class CheckOptionClaimsArgs(BaseModel):
    text: str = Field(min_length=1, max_length=8000, description="The wording to check.")


async def check_option_claims(ctx: ToolContext, args: CheckOptionClaimsArgs) -> ToolOutput:
    _, options = await lm_tools.stored_waterfall(ctx)
    statuses = {o.option.value: o.status.value for o in options}
    found = option_claims(args.text, statuses, get_pipeline_config().config.option_claims)
    if not found:
        return ToolOutput(
            text="no sentence claims conditions are met for an option the rules did not mark met",
            data={"claims": []},
            summary="clean",
        )
    lines = [
        f"- claims conditions met for {', '.join(c.options)}, which the rules did not mark met: "
        f"{c.sentence}"
        for c in found
    ]
    named = tuple(dict.fromkeys(o for c in found for o in c.options))
    return ToolOutput(
        text="\n".join(clean_text(line) for line in lines),
        data={"claims": [{"sentence": c.sentence, "options": list(c.options)} for c in found]},
        summary=f"{len(found)} unsupported claims about {', '.join(named)}",
        evidence_refs=named,
    )


CHECK_OPTION_CLAIMS = Tool(
    "check_option_claims",
    "Check a piece of the draft's wording for a sentence that says an option's conditions are "
    "met when the investor's rules did not mark that option met. Pass just the text to check, up "
    "to 8000 characters. It returns the sentences it found, or says there are none. It only "
    "reports: put the fix in your own answer. It finds the usual wordings, so read the text "
    "yourself as well.",
    CheckOptionClaimsArgs,
    check_option_claims,
    audit_args=lambda args: {"length": len(args.text)},
)
