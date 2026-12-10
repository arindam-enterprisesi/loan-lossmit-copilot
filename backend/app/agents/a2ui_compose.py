"""A model lays out the card under a chat answer (A2UI), and code decides what it may put on it.

The chat agent has already looked things up. ``app.agents.a2ui.blocks`` turns each result into named
data blocks (a series of counts, rows of a table, events, a graph of stages, a filter form ...) and
this module asks a small model one thing: which of those blocks to show, in what order, and as what
(a donut or bar chart, tiles, a table, a timeline, a flowchart, a filter form), using the catalog.

What the model may and may not do:

* It points at a block by its name. It never writes a figure, a date, a case reference or a status:
  those exist only as block data that code made, so CLAUDE.md rules 1 and 2 hold. Its own words
  (headings, captions) may not contain a digit or decision wording (rule 3).
* A button is picked by the ID of an action code offered. The question it asks is code's.
* The plan is compiled by code into A2UI messages and then checked by ``a2ui.validate``, the same
  check the fixed cards pass. If the model is off, slow, wrong twice or fails any check, the fixed
  cards of ``a2ui.build`` are used instead. The words of the answer are never affected.

Logs hold the names of problems, never card text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.agents import a2ui
from app.llm.checks import decision_words
from app.llm.gateway import Gateway, get_gateway
from app.llm.tasks import clean_text
from app.settings import get_settings

logger = logging.getLogger(__name__)

TASK = "chat_cards"
PROMPT = "card-layout@1"
TIMEOUT_SECONDS = 15
ATTEMPTS = 2  # a second try tells the model what was wrong with the first
MAX_PARTS = 40
MAX_DEPTH = 8
MAX_WORDS = 140
MAX_ACTIONS = 12
MAX_REFS = 4
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

Calls = Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any]]]


class Part(BaseModel):
    """One component, as the model writes it. Only the fields its component uses are read."""

    model_config = ConfigDict(extra="forbid")

    id: str
    component: Literal[
        "Column",
        "Row",
        "Card",
        "Heading",
        "Text",
        "Divider",
        "Details",
        "Button",
        "CaseLink",
        "Stats",
        "Badges",
        "Facts",
        "Table",
        "BarChart",
        "DonutChart",
        "Timeline",
        "Flowchart",
        "FilterForm",
    ]
    child: str | None = None
    children: list[str] | None = None
    text: str | None = None
    text_from: str | None = None  # the name of a scalar block
    eyebrow: str | None = None
    subtitle: str | None = None
    subtitle_from: str | None = None
    summary: str | None = None
    caption: str | None = None
    muted: bool | None = None
    open: bool | None = None
    show: str | None = None  # the name of the block this component draws
    action: str | None = None  # the ID of an action code offered
    case_ref: str | None = None
    orientation: Literal["horizontal", "vertical"] | None = None


class CardPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parts: list[Part]


# Which blocks each component can draw, and the property that holds them.
_DRAWS: dict[str, tuple[tuple[str, ...], str]] = {
    "Stats": (("stats", "series"), "items"),
    "Badges": (("badges",), "items"),
    "Facts": (("facts",), "items"),
    "Timeline": (("events",), "items"),
    "BarChart": (("series",), "data"),
    "DonutChart": (("series",), "data"),
    "Flowchart": (("graph",), "data"),
    "FilterForm": (("form",), "form"),
}


class _Compiler:
    def __init__(
        self,
        blocks: Sequence[a2ui.Block],
        actions: Mapping[str, dict[str, Any]],
        ids: Mapping[str, str],
        refs: Sequence[str],
    ) -> None:
        self.refs = frozenset(refs)
        self.blocks = {b.name: b for b in blocks}
        self.actions = actions
        self.ids = ids
        self.data: dict[str, Any] = {}
        self.found: list[str] = []

    def bind(self, name: str) -> dict[str, str]:
        self.data[name] = self.blocks[name].data
        return {"@path": f"/{name}"}

    def block(self, part: Part, shapes: Sequence[str], *, field: str = "show") -> a2ui.Block | None:
        name = getattr(part, field)
        found = self.blocks.get(name or "")
        if found is None:
            self.found.append(f"{part.id}: '{name}' is not the name of a block in the list")
        elif found.shape not in shapes:
            self.found.append(
                f"{part.id}: {part.component} cannot draw '{found.name}' (a {found.shape} block)"
            )
        else:
            return found
        return None

    def words(self, part: Part, field: str) -> str | None:
        raw: str | None = getattr(part, field)
        if raw is None:
            return None
        text = raw.strip()
        if len(text) > MAX_WORDS:
            self.found.append(f"{part.id}: {field} is longer than {MAX_WORDS} characters")
        if re.search(r"\d", text):
            self.found.append(f"{part.id}: {field} has a digit; figures come only from blocks")
        if decision_words(text):
            self.found.append(f"{part.id}: {field} uses decision wording")
        return text

    def words_or_scalar(self, part: Part, field: str) -> str | dict[str, str] | None:
        """Words the model wrote, or a scalar block's text: ``text`` / ``text_from`` and so on."""
        source = getattr(part, f"{field}_from", None)
        if source is not None:
            block = self.block(part, ("scalar",), field=f"{field}_from")
            return self.bind(block.name) if block else None
        return self.words(part, field)

    def component(self, part: Part) -> dict[str, Any] | None:
        kind = part.component
        out: dict[str, Any] = {"id": part.id, "component": kind}
        if kind in ("Column", "Row"):
            out["children"] = part.children or []
            if kind == "Row":
                out["wrap"], out["gap"] = True, 12
            else:
                out["gap"] = 12
        elif kind == "Card":
            out["child"] = part.child
        elif kind == "Heading":
            out |= {
                "text": self.words_or_scalar(part, "text"),
                "eyebrow": self.words(part, "eyebrow"),
                "subtitle": self.words_or_scalar(part, "subtitle"),
            }
        elif kind == "Text":
            out |= {"text": self.words_or_scalar(part, "text")}
            if part.muted:
                out["tone"] = "muted"
        elif kind == "Details":
            out |= {
                "summary": self.words(part, "summary"),
                "child": part.child,
                "open": True if part.open is None else part.open,
            }
        elif kind == "Button":
            action = self.actions.get(part.action or "")
            if action is None:
                self.found.append(f"{part.id}: '{part.action}' is not the ID of an action offered")
                return None
            out |= {
                "child": f"{part.id}_label",
                "variant": "outline",
                "action": {"event": action["event"]},
            }
        elif kind == "CaseLink":
            ref = part.case_ref or ""
            if ref not in self.ids and ref not in self.refs:
                self.found.append(f"{part.id}: '{ref}' is not a case reference in the list")
                return None
            out |= {"caseRef": ref, "label": self.words(part, "text") or "Open the case"}
            if ref in self.ids:
                out["caseId"] = self.ids[ref]
        elif kind == "Table":
            block = self.block(part, ("rows",))
            if block is None:
                return None
            out |= {
                "columns": block.columns,
                "rows": self.bind(block.name),
                "caption": self.words(part, "caption"),
            }
        elif kind in _DRAWS:
            shapes, prop = _DRAWS[kind]
            block = self.block(part, shapes)
            if block is None:
                return None
            out[prop] = self.bind(block.name)
            if kind in ("BarChart", "DonutChart"):
                out["title"] = self.words(part, "text") or block.title
            if kind == "BarChart":
                out["orientation"] = part.orientation or "horizontal"
            if kind in ("Timeline", "Flowchart"):
                out["caption"] = self.words(part, "caption")
        return {k: v for k, v in out.items() if v is not None}


def _depth(components: Sequence[Mapping[str, Any]]) -> int:
    kids = {
        c["id"]: [*([c["child"]] if c.get("child") else []), *(c.get("children") or [])]
        for c in components
    }
    deepest, stack, seen = 0, [("root", 1)], set()
    while stack:
        cid, depth = stack.pop()
        if cid in seen or cid not in kids:
            continue
        seen.add(cid)
        deepest = max(deepest, depth)
        stack += [(kid, depth + 1) for kid in kids[cid]]
    return deepest


def compile_plan(
    plan: CardPlan,
    *,
    blocks: Sequence[a2ui.Block],
    actions: Mapping[str, dict[str, Any]],
    ids: Mapping[str, str],
    surface_id: str,
    refs: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, list[str]]:
    """The A2UI message for a plan, or what is wrong with it. Nothing the model wrote reaches the
    message except words that passed the checks and names that matched a block or an action."""
    compiler = _Compiler(blocks, actions, ids, refs)
    if not 0 < len(plan.parts) <= MAX_PARTS:
        return None, [f"use between 1 and {MAX_PARTS} components"]
    components: list[dict[str, Any]] = []
    for part in plan.parts:
        if (built := compiler.component(part)) is not None:
            components.append(built)
            if part.component == "Button":
                components.append(
                    {
                        "id": f"{part.id}_label",
                        "component": "Text",
                        "text": actions[part.action or ""]["label"],
                    }
                )
    root = next((p for p in plan.parts if p.id == "root"), None)
    if root is None or root.component != "Card":
        compiler.found.append("there must be a component with the id root, and it must be a Card")
    message = {
        "version": a2ui.VERSION,
        "createSurface": {
            "surfaceId": surface_id,
            "catalogId": a2ui.CATALOG_ID,
            "components": components,
            "dataModel": compiler.data,
            "metadata": {"kind": "composed"},
        },
    }
    found = [*compiler.found]
    if not found:
        found += a2ui.validate(message)
        if not found and _depth(components) > MAX_DEPTH:
            found.append(f"nest components no deeper than {MAX_DEPTH} levels")
    return (None, list(dict.fromkeys(found))) if found else (message, [])


# --- what the model is told ----------------------------------------------------------------------


def _describe(block: a2ui.Block) -> dict[str, Any]:
    """A block in a few words: its name, its shape and what it holds. Rows and tiles are named, not
    listed, and a single text is not given at all: a name is enough to point at it."""
    info: dict[str, Any] = {"name": block.name, "shape": block.shape, "holds": block.title}
    data = block.data
    if block.shape == "scalar":
        pass  # one text, named by what it is; the model points at it and never reads it
    elif block.shape == "rows":
        info["rows"] = len(data)
        info["columns"] = [c["label"] for c in block.columns or [] if c["label"]]
    elif block.shape in ("series", "stats", "badges", "facts", "events"):
        info["items"] = len(data)
        key = {
            "series": "label",
            "stats": "label",
            "badges": "text",
            "facts": "label",
            "events": "title",
        }
        info["names"] = [str(item.get(key[block.shape])) for item in data[:12]]
    elif block.shape == "graph":
        info["stages"] = [n["label"] for n in data["nodes"]]
    elif block.shape == "form":
        info["choices"] = [f["label"] for f in data["fields"]]
    return info


_KIND_OF_TOOL = {
    "case_summary": "summary",
    "case_documents": "documents",
    "case_history": "history",
    "case_pipeline": "pipeline",
}


def case_refs(calls: Calls) -> dict[str, bool]:
    """The case references in the look-ups, in order, each with whether it is a loss mitigation
    case (which alone has a pipeline)."""
    refs: dict[str, bool] = {}
    lm = a2ui.COPILOTS["loss_mitigation"]
    for tool, _, result in calls:
        if not a2ui.usable(result):
            continue
        if tool == "list_cases":
            for case in result.get("cases") or []:
                refs.setdefault(str(case["case_ref"]), case.get("copilot") == lm)
        elif tool == "case_summary":
            refs[str(result["case"]["case_ref"])] = result["case"].get("copilot") == lm
        elif "case_ref" in result:
            refs.setdefault(str(result["case_ref"]), result.get("has_pipeline") is True)
    return refs


def actions_for(calls: Calls) -> dict[str, dict[str, Any]]:
    """The follow-up questions a button may ask: code's wording, for the cases in the answer."""
    done = {
        (_KIND_OF_TOOL[tool], str(result.get("case_ref") or result.get("case", {}).get("case_ref")))
        for tool, _, result in calls
        if tool in _KIND_OF_TOOL and a2ui.usable(result)
    }
    menu: dict[str, dict[str, Any]] = {}
    for ref, is_lm in list(case_refs(calls).items())[:MAX_REFS]:
        for kind, label in (
            ("summary", "Summarise {ref}"),
            ("documents", "Documents of {ref}"),
            ("history", "Status history of {ref}"),
            ("pipeline", "Pipeline of {ref}"),
        ):
            if (
                (kind == "pipeline" and not is_lm)
                or (kind, ref) in done
                or len(menu) >= MAX_ACTIONS
            ):
                continue
            menu[f"a{len(menu) + 1}"] = {
                "label": label.format(ref=ref),
                "event": a2ui.follow_up_event(a2ui.follow_up_question(ref, kind), ref),
            }
    return menu


def _variables(
    question: str,
    answer: str,
    blocks: Sequence[a2ui.Block],
    actions: Mapping[str, dict[str, Any]],
    refs: Sequence[str],
    problems: str,
) -> dict[str, Any]:
    return {
        "question": clean_text(question),
        "answer": clean_text(answer),
        # A file name or a typed question cannot close the tag the prompt wraps them in.
        "blocks": "\n".join(clean_text(json.dumps(_describe(b), default=str)) for b in blocks),
        "actions": "\n".join(f"{key}: {value['label']}" for key, value in actions.items())
        or "none",
        "refs": ", ".join(refs) or "none",
        "problems": problems,
    }


# --- the entry point -----------------------------------------------------------------------------


async def compose(
    *,
    question: str,
    answer: str,
    calls: Calls,
    ids: Mapping[str, str],
    citations: Sequence[Mapping[str, Any]],
    prefix: str,
    gateway: Gateway | None = None,
) -> list[dict[str, Any]]:
    """The cards for one answer: laid out by the model when it can be, by fixed templates when
    not. Never raises: a card only adds to the answer's words."""

    def fixed() -> list[dict[str, Any]]:
        return a2ui.build(calls, ids=ids, citations=citations, prefix=prefix)

    settings = get_settings()
    if settings.chat_cards != "model" or (gateway is None and settings.pipeline_llm == "fake"):
        return fixed()
    try:
        shown = a2ui.blocks(calls, ids=ids)
        if not shown:
            return fixed()
        menu = actions_for(calls)
        refs = list(case_refs(calls))
        surface_id = f"{a2ui.surface_base(prefix)}_1"
        gateway = gateway or get_gateway()
        problems = "none"
        for _ in range(ATTEMPTS):
            variables = _variables(question, answer, shown, menu, refs, problems)
            result = await asyncio.wait_for(
                gateway.run(TASK, PROMPT, variables, CardPlan), TIMEOUT_SECONDS
            )
            message, found = compile_plan(
                result.output,
                blocks=shown,
                actions=menu,
                ids=ids,
                surface_id=surface_id,
                refs=refs,
            )
            if message is not None:
                return [message, *a2ui.policy_cards(calls, citations, prefix=prefix, taken=1)]
            logger.warning("a2ui layout rejected: %s", "; ".join(found[:3]))
            problems = "\n".join(found[:8])
    except Exception as exc:  # a card must never break an answer
        logger.warning("a2ui layout failed: %s", type(exc).__name__)
    return fixed()
