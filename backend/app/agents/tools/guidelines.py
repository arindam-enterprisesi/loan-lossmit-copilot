"""Guideline search tools (Feature Design 5 as a tool: the Researcher decides what to search for).

Both read the guideline index only. Every passage ID they return is remembered in
``ToolContext.retrieved``: the agent's final answer may cite those and no others (rule 2), which is
what stops a made-up passage ID from reaching a report. The audit trail of a search says how it ran
(keywords only, or with search by meaning) and how each passage was found: IDs and scores, never
the query or passage text.

Each tool is a ``@tool`` function (docs.langchain.com/oss/python/langchain/tools): its docstring is
the description the model reads, ``args_schema`` is what the model fills in, and ``runtime`` is
hidden from the model and gives the tool the run's ``ToolContext``.
"""

from __future__ import annotations

from typing import Any, Literal

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, Field

from app.agents.tools.context import ToolContext
from app.agents.tools.output import ToolError, ToolOutput
from app.llm.tasks import clean_text
from app.rag.links import PHRASES
from app.rag.store import Hit, SearchRecord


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


def _how(hit: Hit) -> str:
    """How one passage was found, for the audit trail: "section", "words 4.21, meaning 0.41"."""
    found: list[str] = []
    if "section" in hit.found_by:
        found.append("section")
    elif "words" in hit.found_by:
        found.append(f"words {hit.score:.2f}")
    if hit.similarity is not None:
        found.append(f"meaning {hit.similarity:.2f}")
    if hit.relation:
        found.append(f"linked: {hit.relation} {hit.linked_from}")
    return ", ".join(found)


def _mode(record: SearchRecord) -> str:
    return f"{record.mode}: {record.reason}" if record.reason else record.mode


def _may_search(ctx: ToolContext, source_set: str) -> None:
    if ctx.sources is not None and source_set not in ctx.sources:
        raise ToolError(
            f"this agent may not search {source_set!r}; use source_set "
            + " or ".join(repr(s) for s in sorted(ctx.sources))
        )


def _may_open(ctx: ToolContext, passage_id: str) -> None:
    if ctx.sources is None:
        return
    if not any(passage_id in ctx.store.allowed(s) for s in ctx.sources):
        raise ToolError("this agent may not open that passage; use an ID from a search result")


@tool("search_passages", args_schema=SearchPassagesArgs, response_format="content_and_artifact")
async def search_passages(
    query: str,
    runtime: ToolRuntime[ToolContext],
    source_set: Literal["guidelines", "regulation_x"] = "guidelines",
    top_k: int = 5,
) -> tuple[str, ToolOutput]:
    """
    Search the guideline index and return the best-matching passages.

    Each passage comes with its ID, source, section and an excerpt (long passages are cut).
    Use it first, to find what a guideline or rule says about the topic of a finding; search by
    topic, such as 'large deposit sourcing', never by the case's figures or names. You may
    search again with a different query if the passages do not cover the topic. Do not use it to
    read a passage you already have an ID for (use get_passage). It returns 'no supporting
    passage found' when nothing matches: say so, and do not state a rule from memory.
    """
    ctx = runtime.context
    _may_search(ctx, source_set)
    searched = await ctx.store.retrieve(query, source_set, top_k)
    hits = searched.hits
    if not hits:
        return "no supporting passage found", ToolOutput(
            data={"passages": []},
            summary=f"no passages [{_mode(searched.record)}]",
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
        if hit.relation and hit.relation != "concept":
            phrase = PHRASES.get(hit.relation, hit.relation)
            header += f" | link: this passage {phrase} [{hit.linked_from}]"
        elif hit.relation:
            header += f" | link: found through the concept {clean_text(hit.linked_from or '')}"
        blocks.append(f"{header}\n{excerpt}")
        passages.append(
            {
                "id": passage.id,
                "source": hit.source.title,
                "heading": f"{passage.section} {passage.heading}",
                "label": hit.source.label,
                "score": round(hit.score, 4),
                "direct": hit.direct,
                "found_by": list(hit.found_by),
                "similarity": None if hit.similarity is None else round(hit.similarity, 4),
                **(
                    {"relation": hit.relation, "linked_from": hit.linked_from}
                    if hit.relation
                    else {}
                ),
            }
        )
        ctx.retrieved.add(passage.id)
    ids = tuple(p["id"] for p in passages)
    found = ", ".join(f"{hit.passage.id} ({_how(hit)})" for hit in hits)
    return "\n\n".join(blocks), ToolOutput(
        data={"passages": passages},
        summary=f"{len(ids)} passage{'' if len(ids) == 1 else 's'} "
        f"[{_mode(searched.record)}]: {found}",
        evidence_refs=ids,
    )


class GetPassageArgs(BaseModel):
    passage_id: str = Field(
        min_length=3, max_length=200, description="A passage ID from a search result."
    )


@tool("get_passage", args_schema=GetPassageArgs, response_format="content_and_artifact")
async def get_passage(passage_id: str, runtime: ToolRuntime[ToolContext]) -> tuple[str, ToolOutput]:
    """
    Read one guideline passage in full by its ID.

    Use it only after search_passages, when a result's excerpt was cut or is not enough to say
    what the passage requires. The ID must be one a search returned; an unknown ID returns an
    error. It returns the passage's source, heading and complete text. Do not use it to look for
    a topic (use search_passages).
    """
    ctx = runtime.context
    found = ctx.store.passage(passage_id)
    if found is None:
        raise ToolError("no passage with that ID; use an ID from a search result")
    _may_open(ctx, found.id)
    ctx.retrieved.add(found.id)
    header = clean_text(f"[{found.id}] {found.source_title}: {found.heading} | {found.label}")
    return f"{header}\n{clean_text(found.text)}", ToolOutput(
        data={
            "id": found.id,
            "source": found.source_title,
            "heading": found.heading,
            "label": found.label,
        },
        summary=f"passage {found.id}",
        evidence_refs=(found.id,),
    )
