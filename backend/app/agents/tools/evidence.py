"""The Critic's tools: look up the evidence behind a ref, and run the fixed wording checks.

``lookup_evidence`` reads the case's dossier (stored results, open flags, checklist gaps), so the
Critic can check a claim against what is stored instead of what the draft says. ``check_wording``
is the same code the final guardrails run (decision words and figures that are not stored results),
so the Critic can test a sentence before it objects to it. Neither can be overruled by a model: the
code checks still run on the draft whatever the Critic says (``critique``).
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.common.context import fact_line
from app.agents.common.guardrails import blocked_words
from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolError, ToolOutput
from app.llm.checks import check_figures
from app.llm.tasks import clean_text


class LookupEvidenceArgs(BaseModel):
    ref: str = Field(
        min_length=3,
        max_length=100,
        description="A stored result such as assets.dti, a checklist item such as "
        "checklist.w2_two_years, or a flag code such as AL-W106.",
    )


@tool("lookup_evidence", args_schema=LookupEvidenceArgs, response_format="content_and_artifact")
async def lookup_evidence(ref: str, runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    Look up one stored result, checklist item or flag by its ref.

    It returns the value and working (a flag returns its severity and messages). Use it to
    confirm a figure or claim in the draft that you are unsure of against what is stored, citing
    the ref the draft gives. Do not use it for something the evidence in front of you already
    shows, and do not guess a ref: an unknown ref returns an error that lists the ref forms. One
    call looks up one ref.
    """
    dossier = runtime.context.dossier
    if dossier is None:
        raise ToolError("no case dossier is available to look in")
    ref = ref.strip()
    fact = dossier.fact(ref) or next((g for g in dossier.gaps if g.ref == ref), None)
    if fact is not None:
        return fact_line(fact), ToolOutput(
            data={"ref": ref, "label": fact.label, "value": fact.value, "working": fact.working},
            summary=clean_text(f"{ref} = {fact.value}"),
            evidence_refs=(ref,),
        )
    group = next((g for g in dossier.flags if g.code == ref), None)
    if group is not None:
        text = "\n".join(
            clean_text(f"- flag {group.code} ({group.severity}) | {m}") for m in group.messages
        )
        return text, ToolOutput(
            data={"ref": ref, "severity": group.severity, "messages": list(group.messages)},
            summary=f"flag {ref}",
            evidence_refs=(ref,),
        )
    raise ToolError(
        "no stored result or flag with that ref; refs look like assets.dti, "
        "checklist.w2_two_years or a flag code such as AL-W106"
    )


class CheckWordingArgs(BaseModel):
    text: str = Field(min_length=1, max_length=8000, description="The wording to check.")


def _check_wording_audit(args: dict[str, Any]) -> dict[str, Any]:
    # The text is the draft's, so it can carry case text: the trail keeps its length only.
    return {"length": len(str(args.get("text", "")))}


@tool("check_wording", args_schema=CheckWordingArgs, response_format="content_and_artifact")
async def check_wording(text: str, runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    Check a piece of the draft's wording with the fixed code checks.

    The checks find words that read as a decision, which must never appear, and figures that do
    not match any stored result. Use it on any sentence you suspect, such as one that sounds like
    a conclusion or states a number you cannot find in the evidence, passing just that text (up
    to 8000 characters). It returns the blocked words and the unverified figures it found, or
    says the text is clean. It only reports: it does not rewrite the text, so put the fix in your
    own answer. A clean result checks wording and figures only, not whether the claim is true
    (use lookup_evidence for that).
    """
    ctx = runtime.context
    words = blocked_words(text, ctx.config.extra_blocked_words)
    figures = check_figures(text, ctx.allowed_numbers | ctx.computed_numbers)
    if not words and not figures:
        return "no decision wording; every figure matches a stored result", ToolOutput(
            data={"blocked_words": [], "unverified_figures": []},
            summary="clean",
        )
    lines = []
    if words:
        lines.append(f"decision wording: {', '.join(words)}")
    if figures:
        lines.append(f"figures that are not stored results: {', '.join(figures)}")
    return "\n".join(lines), ToolOutput(
        data={"blocked_words": words, "unverified_figures": figures},
        summary=f"{len(words)} blocked words, {len(figures)} unverified figures",
    )


check_wording.metadata = {"audit": _check_wording_audit}
