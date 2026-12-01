"""Guideline search tools (Feature Design 5 as a tool: the Researcher decides what to search for).

Both read the guideline index only. Every passage ID they return is remembered in
``ToolContext.retrieved``: the agent's final answer may cite those and no others (rule 2), which is
what stops a made-up passage ID from reaching a report.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.tools.base import Tool, ToolContext, ToolError, ToolOutput
from app.llm.tasks import clean_text


class SearchPassagesArgs(BaseModel):
    query: str = Field(
        min_length=3,
        max_length=300,
        description="What to look for: a topic or question, not a figure from the case.",
    )
    source_set: Literal["guidelines", "regulation_x"] = Field(
        default="guidelines",
        description="'guidelines' for the investor guide and lender overlay; 'regulation_x' for "
        "the servicing rule.",
    )
    top_k: int = Field(default=5, ge=1, le=10, description="How many passages to return.")


async def search_passages(ctx: ToolContext, args: SearchPassagesArgs) -> ToolOutput:
    hits = ctx.store.search(args.query, args.source_set, args.top_k)
    if not hits:
        return ToolOutput(
            text="no supporting passage found", data={"passages": []}, summary="no passages"
        )
    limit = ctx.config.tools.max_passage_chars
    blocks: list[str] = []
    passages: list[dict[str, Any]] = []
    for hit in hits:
        passage = hit.passage
        excerpt = clean_text(passage.text)
        if len(excerpt) > limit:
            excerpt = excerpt[: limit - 6] + " [cut]"
        header = clean_text(
            f"[{passage.id}] {hit.source.title}, section {passage.section}: {passage.heading} "
            f"| {hit.source.label}"
        )
        blocks.append(f"{header}\n{excerpt}")
        passages.append(
            {
                "id": passage.id,
                "source": hit.source.title,
                "heading": f"{passage.section} {passage.heading}",
                "label": hit.source.label,
                "score": round(hit.score, 4),
                "direct": hit.direct,
            }
        )
        ctx.retrieved.add(passage.id)
    ids = tuple(p["id"] for p in passages)
    return ToolOutput(
        text="\n\n".join(blocks),
        data={"passages": passages},
        summary=f"{len(ids)} passage{'' if len(ids) == 1 else 's'}: {', '.join(ids)}",
        evidence_refs=ids,
    )


class GetPassageArgs(BaseModel):
    passage_id: str = Field(
        min_length=3, max_length=200, description="A passage ID from a search result."
    )


async def get_passage(ctx: ToolContext, args: GetPassageArgs) -> ToolOutput:
    found = ctx.store.passage(args.passage_id)
    if found is None:
        raise ToolError("no passage with that ID; use an ID from a search result")
    ctx.retrieved.add(found.id)
    header = clean_text(f"[{found.id}] {found.source_title}: {found.heading} | {found.label}")
    return ToolOutput(
        text=f"{header}\n{clean_text(found.text)}",
        data={
            "id": found.id,
            "source": found.source_title,
            "heading": found.heading,
            "label": found.label,
        },
        summary=f"passage {found.id}",
        evidence_refs=(found.id,),
    )


SEARCH_PASSAGES = Tool(
    "search_passages",
    "Search the guideline index and return the best-matching passages with their IDs. "
    "Use it to find what a guideline or rule requires for a finding.",
    SearchPassagesArgs,
    search_passages,
)
GET_PASSAGE = Tool(
    "get_passage",
    "Read one guideline passage in full by its ID, when a search result is not enough.",
    GetPassageArgs,
    get_passage,
)
