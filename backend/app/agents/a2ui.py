"""A2UI cards for the staff chat.

A2UI (Agent-to-User Interface) lets an agent describe an interface as structured JSON messages
that the client draws with its own components, instead of answering only in prose. The messages
follow the A2UI v1.0 protocol: ``{"version": "1.0", "createSurface": {...}}``, a flat list of
components that refer to each other by ID, exactly one component with the ID ``root``, and values
that are either literals or bindings into a data model (``{"@path": "/cases"}``).

Every figure on a card comes from a look-up (CLAUDE.md rules 1 and 2): code turns each look-up
result into data "blocks" (a series of counts, rows of a table, events, a graph of stages ...) that
become the card's data model. Two things then lay the blocks out:

* ``build`` below, with fixed templates. It always works, with no model, and is the fallback.
* ``app.agents.a2ui_compose``, where a model chooses which blocks to show and how (a chart, a
  table, a timeline, a flowchart, a filter form), from the catalog below. It can only point at
  blocks by name: it never writes a figure, a link or a button's question.

Each card is checked against the catalog before it leaves the server, and any text that uses
decision wording is left out (rule 3). The client checks the same catalog again and only draws
components it knows. A button on a card does one thing: it asks the chat a follow-up question,
exactly as if the person had typed it.

Nothing here touches the database or a model. Logs hold the names of problems, never card text.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any

from app.llm.checks import decision_words

logger = logging.getLogger(__name__)

VERSION = "1.0"
CATALOG_ID = "urn:lending-copilot:a2ui:assistant:v1"
MAX_SURFACES = 3
MAX_COMPONENTS = 400
MAX_DATA_BYTES = 200_000
MAX_QUESTION = 1000
# The one thing a button may do: put a question to the chat.
FOLLOW_UP = "ask_followup"

# The components a card may use, and the properties each may carry besides ``id`` and ``component``.
# The names Column, Row, Card, Text, Divider, Button and Table follow the A2UI basic catalog; the
# rest are this app's own. The charts and the flowchart are drawn by the client with recharts and
# @xyflow/react; a model never writes a figure into any of them, it only points at data.
CATALOG: dict[str, frozenset[str]] = {
    "Column": frozenset({"children", "gap"}),
    "Row": frozenset({"children", "gap", "wrap"}),
    "Card": frozenset({"child", "tone"}),
    "Heading": frozenset({"text", "eyebrow", "subtitle"}),
    "Text": frozenset({"text", "tone"}),
    "Stat": frozenset({"label", "value", "hint"}),
    "Badge": frozenset({"text", "tone"}),
    "Divider": frozenset(),
    "Facts": frozenset({"items"}),
    "Stats": frozenset({"items"}),
    "Badges": frozenset({"items"}),
    "Table": frozenset({"columns", "rows", "caption"}),
    "BarChart": frozenset({"title", "data", "orientation"}),
    "DonutChart": frozenset({"title", "data"}),
    "Timeline": frozenset({"items", "caption"}),
    "Flowchart": frozenset({"data", "caption"}),
    "FilterForm": frozenset({"form"}),
    "Details": frozenset({"summary", "child", "open"}),
    "CaseLink": frozenset({"caseId", "caseRef", "label"}),
    "Button": frozenset({"child", "action", "variant"}),
}
TABLE_KINDS = frozenset({"text", "badge", "case", "action"})
ORIENTATIONS = frozenset({"horizontal", "vertical"})
MAX_ROWS = 60  # rows of a chart, timeline or list of tiles
MAX_NODES = 30
MAX_EDGES = 60
MAX_FIELDS = 4
MAX_OPTIONS = 12
TONES = frozenset({"plain", "good", "watch", "bad"})  # a Badge or a Card
TEXT_TONES = frozenset({"plain", "muted"})  # a Text
_SURFACE_KEYS = frozenset({"surfaceId", "catalogId", "components", "dataModel", "metadata"})
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Copilot names, as the chat words them. A test keeps this in step with ``chat.COPILOTS``.
COPILOTS = {
    "mortgage_underwriting": "Mortgage underwriting",
    "loss_mitigation": "Mortgage loss mitigation",
    "personal_loan": "Personal loan",
}
_LANE_TONE = {
    "Information missing": "watch",
    "Outside policy": "bad",
    "Exceptions to review": "watch",
    "No exceptions found": "good",
}
_RULE_TONE = {
    "within": "good",
    "review": "watch",
    "exception": "watch",
    "outside": "bad",
    "prohibited": "bad",
    "cannot_check": "watch",
}
_FLAG_TONE = {"error": "bad", "warning": "watch", "info": "plain"}
_DOCUMENT_TONE = {
    "reviewed": "good",
    "needs_review": "watch",
    "type_needed": "watch",
    "failed": "bad",
}
_CHECK_TONE = {"clear": "good", "issue_found": "watch"}
_GROUP_TITLE = {
    "copilot": "Cases by copilot",
    "status": "Cases by status",
    "lane": "Cases by queue lane",
    "outcome": "Outcomes a person has recorded",
}


# --- checking a card -----------------------------------------------------------------------------


def _strings(value: Any) -> Iterator[str]:
    """Every text a card shows. The IDs and component names are not text."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if key not in ("id", "component"):
                yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _pointer(model: Any, path: str) -> Any:
    """A JSON Pointer (RFC 6901) into the data model. Raises KeyError when it leads nowhere."""
    if path in ("", "/"):
        return model
    current = model
    for raw in path.split("/")[1:]:
        part = raw.replace("~1", "/").replace("~0", "~")
        try:
            current = current[int(part)] if isinstance(current, list) else current[part]
        except (KeyError, IndexError, ValueError, TypeError):
            raise KeyError(path) from None
    return current


def _check_event(event: Any, found: list[str]) -> None:
    ok = (
        isinstance(event, dict)
        and event.get("name") == FOLLOW_UP
        and isinstance(event.get("userMessage"), str)
        and 0 < len(event["userMessage"].strip()) <= MAX_QUESTION
    )
    if not ok:
        found.append("an action that is not a follow-up question")


def _check_table(component: Mapping[str, Any], model: Any, found: list[str]) -> None:
    columns = component.get("columns")
    if not isinstance(columns, list) or not columns:
        found.append("a table without columns")
        return
    keys: list[str] = []
    for column in columns:
        if (
            not isinstance(column, dict)
            or not isinstance(column.get("key"), str)
            or not isinstance(column.get("label"), str)
            or column.get("kind", "text") not in TABLE_KINDS
        ):
            found.append("a table column that is not valid")
            return
        keys.append(column["key"])
    rows = component.get("rows")
    if isinstance(rows, dict):
        try:
            rows = _pointer(model, rows["@path"]) if isinstance(rows.get("@path"), str) else None
        except KeyError:
            rows = None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        found.append("table rows that are not a list of rows")
        return
    for row in rows:
        for column in columns:
            cell = row.get(column["key"])
            if column.get("kind") == "action" and cell is not None:
                _check_event(cell.get("event") if isinstance(cell, dict) else None, found)


def _bound(value: Any, model: Any) -> Any:
    """What a property holds: a literal as it is, a binding as the data it points at (or None)."""
    if isinstance(value, dict) and "@path" in value:
        try:
            return _pointer(model, value["@path"]) if isinstance(value["@path"], str) else None
        except KeyError:
            return None
    return value


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _list_of(value: Any, rule: Callable[[dict[str, Any]], bool], *, most: int = MAX_ROWS) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= most
        and all(isinstance(item, dict) and rule(item) for item in value)
    )


def _tone_ok(item: Mapping[str, Any]) -> bool:
    return item.get("tone") is None or item["tone"] in TONES


def _optional_text(item: Mapping[str, Any], *keys: str) -> bool:
    return all(item.get(k) is None or _is_text(item[k]) for k in keys)


def _graph_ok(graph: Any) -> bool:
    if not isinstance(graph, dict):
        return False
    nodes, edges = graph.get("nodes"), graph.get("edges")
    if (
        not _list_of(
            nodes or [],
            lambda n: (
                bool(_ID.match(str(n.get("id", ""))))
                and _is_text(n.get("label"))
                and _tone_ok(n)
                and _optional_text(n, "note")
            ),
            most=MAX_NODES,
        )
        or not nodes
    ):
        return False
    known = {n["id"] for n in nodes}
    return len(known) == len(nodes) and _list_of(
        edges or [],
        lambda e: e.get("from") in known and e.get("to") in known,
        most=MAX_EDGES,
    )


def _form_ok(form: Any) -> bool:
    """A filter form: a question's opening words, and fields whose chosen options add a phrase."""
    if (
        not isinstance(form, dict)
        or not _is_text(form.get("base"))
        or not _is_text(form.get("submit"))
    ):
        return False
    fields = form.get("fields")
    if (
        not _list_of(
            fields or [],
            lambda f: (
                bool(_ID.match(str(f.get("name", ""))))
                and _is_text(f.get("label"))
                and _is_text(f.get("phrase"))
                and "{}" in f["phrase"]
                and isinstance(f.get("options"), list)
                and 0 < len(f["options"]) <= MAX_OPTIONS
                and _list_of(
                    f["options"], lambda o: _is_text(o.get("value")) and _is_text(o.get("label"))
                )
            ),
            most=MAX_FIELDS,
        )
        or not fields
    ):
        return False
    names = [f["name"] for f in fields]
    longest = sum(len(f["phrase"]) + max(len(o["label"]) for o in f["options"]) for f in fields)
    return len(set(names)) == len(names) and len(form["base"]) + longest + 1 <= MAX_QUESTION


# What each data-showing component needs from the data it points at. A table is checked apart.
_DATA_RULES: dict[str, tuple[str, str, Callable[[Any], bool]]] = {
    "Stats": (
        "items",
        "tiles that are not label and value",
        lambda v: _list_of(
            v,
            lambda i: (
                _is_text(i.get("label"))
                and (_is_text(i.get("value")) or _is_number(i.get("value")))
                and _optional_text(i, "hint")
            ),
        ),
    ),
    "Badges": (
        "items",
        "badges that are not text and tone",
        lambda v: _list_of(v, lambda i: _is_text(i.get("text")) and _tone_ok(i)),
    ),
    "Facts": (
        "items",
        "facts that are not label and value",
        lambda v: _list_of(v, lambda i: _is_text(i.get("label")) and _is_text(i.get("value"))),
    ),
    "BarChart": (
        "data",
        "chart data that is not label and number",
        lambda v: _list_of(
            v, lambda i: _is_text(i.get("label")) and _is_number(i.get("value")) and _tone_ok(i)
        ),
    ),
    "DonutChart": (
        "data",
        "chart data that is not label and number",
        lambda v: _list_of(
            v, lambda i: _is_text(i.get("label")) and _is_number(i.get("value")) and _tone_ok(i)
        ),
    ),
    "Timeline": (
        "items",
        "timeline steps that are not date and title",
        lambda v: _list_of(
            v,
            lambda i: (
                _is_text(i.get("when"))
                and _is_text(i.get("title"))
                and _optional_text(i, "detail")
                and _tone_ok(i)
            ),
        ),
    ),
    "Flowchart": ("data", "a flowchart that is not stages and arrows", _graph_ok),
    "FilterForm": ("form", "a filter form that is not valid", _form_ok),
}


def _check_data(name: str, component: Mapping[str, Any], model: Any, found: list[str]) -> None:
    prop, problem, rule = _DATA_RULES[name]
    if prop not in component or not rule(_bound(component[prop], model)):
        found.append(problem)
    if name == "BarChart" and component.get("orientation", "horizontal") not in ORIENTATIONS:
        found.append("a chart direction that does not exist")


def validate(message: Mapping[str, Any]) -> list[str]:
    """What is wrong with a ``createSurface`` message; an empty list means it may be sent."""
    found: list[str] = []
    if message.get("version") != VERSION:
        found.append("wrong version")
    if set(message) != {"version", "createSurface"}:
        return [*found, "not a createSurface message"]
    surface = message["createSurface"]
    if not isinstance(surface, dict):
        return [*found, "createSurface is not an object"]
    if set(surface) - _SURFACE_KEYS:
        found.append("unknown createSurface fields")
    if not isinstance(surface.get("surfaceId"), str) or not surface["surfaceId"]:
        found.append("no surfaceId")
    if surface.get("catalogId") != CATALOG_ID:
        found.append("wrong catalog")
    model = surface.get("dataModel", {})
    if not isinstance(model, dict) or len(json.dumps(model, default=str)) > MAX_DATA_BYTES:
        found.append("data model missing or too large")
        model = {}
    listed = surface.get("components")
    if not isinstance(listed, list) or not 0 < len(listed) <= MAX_COMPONENTS:
        return [*found, "components missing or too many"]

    by_id: dict[str, dict[str, Any]] = {}
    for component in listed:
        if not isinstance(component, dict) or not isinstance(component.get("id"), str):
            found.append("a component without an ID")
            continue
        cid = component["id"]
        if not _ID.match(cid):
            found.append("an ID that is not an identifier")
        if cid in by_id:
            found.append("a repeated ID")
        by_id[cid] = component
        name = component.get("component")
        if name not in CATALOG:
            found.append("a component that is not in the catalog")
            continue
        if set(component) - CATALOG[name] - {"id", "component"}:
            found.append(f"a property {name} does not have")
        tone = component.get("tone")
        if tone is not None and tone not in (TEXT_TONES if name == "Text" else TONES):
            found.append("a tone that does not exist")
        if name == "Table":
            _check_table(component, model, found)
        if name in _DATA_RULES:
            _check_data(name, component, model, found)
        if name == "Button":
            action = component.get("action")
            _check_event(action.get("event") if isinstance(action, dict) else None, found)
    if "root" not in by_id:
        return [*found, "no root component"]

    children: dict[str, list[str]] = {}
    for cid, component in by_id.items():
        kids: list[Any] = []
        if "child" in component:
            kids.append(component["child"])
        if "children" in component:
            listed_kids = component["children"]
            kids.extend(listed_kids if isinstance(listed_kids, list) else [None])
        if any(not isinstance(kid, str) or kid not in by_id for kid in kids):
            found.append("a child that does not exist")
        children[cid] = [kid for kid in kids if isinstance(kid, str) and kid in by_id]

    reached: set[str] = set()
    stack = ["root"]
    while stack:
        cid = stack.pop()
        if cid in reached:
            found.append("a component used twice or a loop")
            continue
        reached.add(cid)
        stack.extend(children[cid])
    if reached != set(by_id):
        found.append("a component that cannot be reached from root")
    if any(decision_words(text) for text in _strings([listed, model])):
        found.append("decision wording")
    return list(dict.fromkeys(found))


# --- the data behind a card ----------------------------------------------------------------------


def _t(value: Any) -> str:
    """Text for a card; nothing at all if it uses decision wording (CLAUDE.md rule 3)."""
    text = "" if value is None else str(value).strip()
    return "" if decision_words(text) else text


def _label(value: Any) -> str:
    return _t(str(value).replace("_", " ").capitalize())


def _money(value: Any) -> str:
    try:
        return f"{Decimal(str(value)):,.2f}"
    except InvalidOperation:
        return _t(value)


def _badge(text: Any, tone: str = "plain") -> dict[str, str]:
    return {"text": _t(text), "tone": tone}


_QUESTIONS = {
    "summary": "Summarise {ref}.",
    "documents": "Show the documents for {ref}.",
    "history": "Show the status history of {ref}.",
    "pipeline": "Show the pipeline of {ref}.",
}


def follow_up_question(ref: str, kind: str) -> str:
    return _QUESTIONS[kind].format(ref=ref)


def follow_up_event(question: str, ref: str) -> dict[str, Any]:
    return {"name": FOLLOW_UP, "userMessage": question, "context": {"caseRef": ref}}


@dataclass(frozen=True)
class Block:
    """One piece of data a card can show, made by code from a look-up result.

    ``shape`` says what it is and so which components can show it: ``series`` (label and a number:
    a chart or tiles), ``stats`` (label, value, hint: tiles), ``rows`` (a table, with its
    ``columns``), ``events`` (a timeline), ``graph`` (a flowchart), ``facts``, ``badges``, ``form``
    (a filter) or ``scalar`` (one text). ``title`` says in words what it holds.
    """

    name: str
    shape: str
    title: str
    data: Any
    columns: list[dict[str, str]] | None = None


def _rows(
    name: str, title: str, columns: list[dict[str, str]], rows: list[dict[str, Any]]
) -> list[Block]:
    return [Block(name, "rows", title, rows, columns)] if rows else []


def _series(counts: Mapping[str, int], *, words: Callable[[str], str] = _t) -> list[dict[str, Any]]:
    """Counts as chart data, the biggest first (code did the counting)."""
    ordered = sorted(counts.items(), key=lambda item: (-int(item[1]), str(item[0])))
    return [{"label": words(k), "value": int(v), "tone": "plain"} for k, v in ordered]


# The staff statuses and queue lanes a filter offers. A test keeps these in step with ``chat``.
STATUSES = (
    "Open",
    "Referred",
    "Started, not submitted",
    "With our team",
    "Draft",
    "Submitted",
    "Checking documents",
    "More information needed",
    "Waiting for your response",
    "Outcome recorded",
    "Withdrawn",
)
LANES = tuple(_LANE_TONE)


def _filter_form() -> dict[str, Any]:
    """Choices that, once made, become a follow-up question: the chat answers it the usual way."""

    def options(values: Sequence[str]) -> list[dict[str, str]]:
        return [{"value": v, "label": v} for v in values]

    return {
        "base": "Show the cases",
        "submit": "Show these cases",
        "fields": [
            {
                "name": "copilot",
                "label": "Copilot",
                "phrase": "for {}",
                "options": options(list(COPILOTS.values())),
            },
            {
                "name": "status",
                "label": "Status",
                "phrase": "with the status {}",
                "options": options(STATUSES),
            },
            {
                "name": "lane",
                "label": "Queue lane",
                "phrase": "in the queue lane {}",
                "options": options(LANES),
            },
        ],
    }


def _count_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    counts = out.get("counts") or {}
    if not counts:
        return []
    group = str(out.get("group_by", ""))
    scope = ["Cases waiting on us" if args.get("waiting_on_us") else "Every case you can see"]
    if args.get("copilot") in COPILOTS:
        scope.append(COPILOTS[args["copilot"]])
    return [
        Block(
            "counts",
            "series",
            _GROUP_TITLE.get(group, "Cases"),
            _series(counts, words=_label if group == "outcome" else _t),
        ),
        Block("scope", "scalar", "What was counted", " · ".join(scope)),
        Block(
            "counted",
            "scalar",
            "How it was counted",
            f"Counted by code from {out.get('cases_counted', 0)} case records",
        ),
    ]


_LIST_COLUMNS = [
    {"key": "case", "label": "Case", "kind": "case"},
    {"key": "borrower", "label": "Borrower"},
    {"key": "copilot", "label": "Copilot"},
    {"key": "status", "label": "Status", "kind": "badge"},
    {"key": "lane", "label": "Queue lane", "kind": "badge"},
    {"key": "flags", "label": "Open flags"},
    {"key": "last", "label": "Last activity"},
    {"key": "action", "label": "", "kind": "action"},
]


def _list_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    cases = out.get("cases") or []
    if not cases:
        return []
    rows = []
    for case in cases:
        ref = str(case["case_ref"])
        lane = case.get("lane")
        rows.append(
            {
                "case": {"caseRef": ref, **({"caseId": ids[ref]} if ref in ids else {})},
                "borrower": _t(case.get("borrower")),
                "copilot": _t(case.get("copilot")),
                "status": _badge(case.get("status")),
                "lane": _badge(lane, _LANE_TONE.get(str(lane), "plain")) if lane else None,
                "flags": str(case.get("open_flags", 0)),
                "last": _t(case.get("last_activity")),
                "action": {
                    "label": "Summarise",
                    "event": follow_up_event(follow_up_question(ref, "summary"), ref),
                },
            }
        )
    total, shown = int(out.get("total", len(cases))), int(out.get("shown", len(cases)))
    found = f"{total} found" if shown >= total else f"{total} found, the first {shown} shown"
    blocks = [
        Block("cases", "rows", "Cases", rows, _LIST_COLUMNS),
        Block("found", "scalar", "How many cases were found", found),
    ]
    only_shown = "" if shown >= total else " (of the cases shown)"
    for name, key, title in (
        ("by_status", "status", "Cases by status"),
        ("by_copilot", "copilot", "Cases by copilot"),
    ):
        tally: dict[str, int] = {}
        for case in cases:
            if case.get(key):
                tally[str(case[key])] = tally.get(str(case[key]), 0) + 1
        if len(tally) > 1:
            blocks.append(Block(name, "series", title + only_shown, _series(tally)))
    blocks.append(Block("filter", "form", "Choices that filter the cases again", _filter_form()))
    return blocks


def _case_badges(case: Mapping[str, Any]) -> list[dict[str, str]]:
    badges = [_badge(case.get("status"))]
    if case.get("lane"):
        badges.append(_badge(case["lane"], _LANE_TONE.get(case["lane"], "plain")))
    if case.get("waiting_on_us"):
        badges.append(_badge("Waiting on us", "watch"))
    return badges


def _case_stats(out: Mapping[str, Any]) -> list[dict[str, str]]:
    case = out["case"]
    stats = []
    if requested := out.get("requested"):
        term = requested.get("term_months")
        hint = (
            f"{requested.get('currency', '')} · {term} months"
            if term
            else requested.get("currency")
        )
        stats.append(
            {"label": "Amount requested", "value": _money(requested["amount"]), "hint": _t(hint)}
        )
    stats.append({"label": "Open flags", "value": str(case.get("open_flags", 0))})
    stats.append({"label": "Last activity", "value": _t(case.get("last_activity"))})
    return stats


def _case_facts(out: Mapping[str, Any]) -> list[dict[str, str]]:
    facts: list[dict[str, str]] = []
    requested = out.get("requested")
    if requested and requested.get("purpose"):
        facts.append({"label": "Purpose", "value": _t(requested["purpose"])})
    if out.get("waiting_on_borrower_for"):
        facts.append(
            {"label": "Waiting on the borrower for", "value": _t(out["waiting_on_borrower_for"])}
        )
    if report := out.get("latest_report"):
        described = f"{_label(report['kind'])}, version {report['version']}"
        facts.append(
            {"label": "Latest report", "value": f"{described}, {_label(report['status'])}"}
        )
    if record := out.get("loan_record"):
        facts += [
            {"label": "Investor", "value": _t(record.get("investor"))},
            {"label": "Monthly payment", "value": _money(record.get("monthly_payment"))},
            {"label": "Months behind", "value": str(record.get("months_delinquent"))},
            {"label": "Arrears", "value": _money(record.get("arrears_amount"))},
        ]
    return [f for f in facts if f["value"]]


def _case_checks(out: Mapping[str, Any]) -> list[dict[str, str]]:
    return [
        _badge(f"{_label(c['kind'])}: {_label(c['result'])}", _CHECK_TONE.get(c["result"], "plain"))
        for c in out.get("recorded_checks") or []
    ]


def _case_tables(out: Mapping[str, Any]) -> list[Block]:
    """The sections of a case: each a table of what the look-up returned, in the order shown."""
    blocks: list[Block] = []
    rules = [
        {
            "rule": _t(r.get("rule_id")),
            "title": _t(r.get("title")),
            "status": _badge(
                _label(r.get("status")), _RULE_TONE.get(str(r.get("status")), "plain")
            ),
            "detail": _t(r.get("detail")),
        }
        for r in out.get("rules_not_within_policy") or []
    ]
    blocks += _rows(
        "rules",
        "Rules not within policy",
        [
            {"key": "rule", "label": "Rule"},
            {"key": "title", "label": "Check"},
            {"key": "status", "label": "Result", "kind": "badge"},
            {"key": "detail", "label": "Detail"},
        ],
        rules,
    )
    exceptions = [
        {
            "rule": _t(e.get("rule_id")),
            "status": _badge(_label(e.get("status"))),
            "reason": _t(e.get("reason")),
        }
        for e in out.get("exceptions") or []
    ]
    blocks += _rows(
        "exceptions",
        "Exceptions",
        [
            {"key": "rule", "label": "Rule"},
            {"key": "status", "label": "Status", "kind": "badge"},
            {"key": "reason", "label": "Reason"},
        ],
        exceptions,
    )
    figures = [
        {"figure": _t(f.get("name")), "value": _t(f.get("value")), "working": _t(f.get("working"))}
        for f in out.get("affordability_figures") or []
    ]
    blocks += _rows(
        "figures",
        "Affordability figures",
        [
            {"key": "figure", "label": "Figure"},
            {"key": "value", "label": "Value"},
            {"key": "working", "label": "Working"},
        ],
        figures,
    )
    terms = [
        {
            "amount": _money(t["amount"]),
            "term": f"{t['term_months']} months",
            "status": _badge(_label(t["status"])),
        }
        for t in out.get("revised_terms") or []
    ]
    blocks += _rows(
        "terms",
        "Revised terms",
        [
            {"key": "amount", "label": "Amount"},
            {"key": "term", "label": "Term"},
            {"key": "status", "label": "Status", "kind": "badge"},
        ],
        terms,
    )
    outcomes = []
    for o in out.get("recorded_outcomes") or []:
        reasons = o.get("reasons")
        text = "; ".join(map(str, reasons)) if isinstance(reasons, list) else reasons
        outcomes.append(
            {"outcome": _label(o.get("outcome")), "date": _t(o.get("date")), "reasons": _t(text)}
        )
    blocks += _rows(
        "outcomes",
        "Outcomes a person recorded",
        [
            {"key": "outcome", "label": "Outcome a person recorded"},
            {"key": "date", "label": "Date"},
            {"key": "reasons", "label": "Reasons"},
        ],
        outcomes,
    )
    flags = [
        {
            "code": _t(f.get("code")),
            "severity": _badge(
                _label(f.get("severity")), _FLAG_TONE.get(str(f.get("severity")), "plain")
            ),
            "message": _t(f.get("message")),
        }
        for f in out.get("open_flags") or []
    ]
    blocks += _rows(
        "flags",
        "Open flags",
        [
            {"key": "code", "label": "Flag"},
            {"key": "severity", "label": "Severity", "kind": "badge"},
            {"key": "message", "label": "Message"},
        ],
        flags,
    )
    return blocks


def _case_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    case = out["case"]
    blocks = [
        Block("ref", "scalar", "The case reference", str(case["case_ref"])),
        Block("copilot", "scalar", "The copilot", _t(case.get("copilot"))),
        Block("borrower", "scalar", "The borrower", _t(case.get("borrower"))),
        Block("badges", "badges", "The status and queue lane", _case_badges(case)),
        Block("stats", "stats", "Amount requested, open flags and last activity", _case_stats(out)),
    ]
    if facts := _case_facts(out):
        blocks.append(Block("facts", "facts", "Purpose, loan record and latest report", facts))
    if checks := _case_checks(out):
        blocks.append(Block("checks", "badges", "Checks a person recorded", checks))
    return blocks + _case_tables(out)


_DOCUMENT_COLUMNS = [
    {"key": "file", "label": "File"},
    {"key": "type", "label": "Type"},
    {"key": "status", "label": "Status", "kind": "badge"},
    {"key": "values", "label": "Values read"},
]
_VALUE_COLUMNS = [
    {"key": "field", "label": "Field"},
    {"key": "value", "label": "Value"},
    {"key": "certainty", "label": "Certainty"},
    {"key": "review", "label": "Review"},
]


def _document_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    documents = out.get("documents") or []
    if not documents:
        return []
    rows = [
        {
            "file": _t(d.get("file_name")),
            "type": _label(d.get("type")),
            "status": _badge(
                _label(d.get("status")), _DOCUMENT_TONE.get(str(d.get("status")), "plain")
            ),
            "values": str(len(d.get("values") or [])),
        }
        for d in documents
    ]
    blocks = [
        Block("ref", "scalar", "The case reference", str(out["case_ref"])),
        Block("documents", "rows", "The documents on the file", rows, _DOCUMENT_COLUMNS),
    ]
    for number, document in enumerate(documents, start=1):
        if document.get("values"):
            values = [
                {
                    "field": _t(v.get("name")),
                    "value": _t(v.get("value")),
                    "certainty": _label(v.get("certainty")),
                    "review": _label(v.get("review")),
                }
                for v in document["values"]
            ]
            name = _t(document.get("file_name")) or "a document"
            blocks.append(
                Block(
                    f"values_{number}", "rows", f"Values read from {name}", values, _VALUE_COLUMNS
                )
            )
    return blocks


_STAGE_TONE = {
    "done": "good",
    "running": "watch",
    "waiting": "watch",
    "out_of_date": "watch",
    "blocked": "watch",
    "failed": "bad",
    "not_started": "plain",
}
_STAGE_WORDS = {
    "done": "Done",
    "running": "Running",
    "waiting": "Waiting on a person",
    "out_of_date": "Out of date",
    "blocked": "Blocked",
    "failed": "Failed",
    "not_started": "Not started",
}


def _pipeline_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    stages = out.get("stages") or []
    if not out.get("has_pipeline") or not stages:
        return []
    nodes = []
    for stage in stages:
        note = _STAGE_WORDS.get(str(stage.get("status")), _label(stage.get("status")))
        if reason := _t(stage.get("reason"))[:140]:
            note = f"{note}: {reason}"
        nodes.append(
            {
                "id": str(stage["stage"]),
                "label": _t(stage.get("name")),
                "tone": _STAGE_TONE.get(str(stage.get("status")), "plain"),
                "note": note,
            }
        )
    known = {n["id"] for n in nodes}
    edges = [e for e in out.get("links") or [] if e.get("from") in known and e.get("to") in known]
    done = sum(1 for s in stages if s.get("status") == "done")
    return [
        Block("ref", "scalar", "The case reference", str(out["case_ref"])),
        Block(
            "pipeline",
            "graph",
            "The pipeline's stages and the order they follow, coloured by where each stands",
            {"nodes": nodes, "edges": edges},
        ),
        Block(
            "progress",
            "scalar",
            "How far along the pipeline is",
            f"{done} of {len(stages)} stages done",
        ),
    ]


def _history_blocks(args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids) -> list[Block]:
    changes = out.get("changes") or []
    if not changes:
        return []
    items = []
    for change in changes:
        parts = (f"From {_t(change.get('from'))}", _t(change.get("reason")), _t(change.get("by")))
        items.append(
            {
                "when": _t(change.get("date")),
                "title": _t(change.get("to")),
                "detail": " · ".join(p for p in parts if p and p != "From "),
                "tone": "plain",
            }
        )
    return [
        Block("ref", "scalar", "The case reference", str(out["case_ref"])),
        Block("history", "events", "The case's status changes, newest first", items),
        Block("changes", "scalar", "How many changes", f"{len(items)} status changes"),
    ]


Ids = Mapping[str, str]
MakeBlocks = Callable[[Mapping[str, Any], Mapping[str, Any], Ids], list[Block]]
_BLOCKS: dict[str, MakeBlocks] = {
    "count_cases": _count_blocks,
    "list_cases": _list_blocks,
    "case_summary": _case_blocks,
    "case_documents": _document_blocks,
    "case_pipeline": _pipeline_blocks,
    "case_history": _history_blocks,
}
MAX_BLOCKS = 40


def usable(result: Any) -> bool:
    return (
        isinstance(result, Mapping) and "error" not in result and result.get("found") is not False
    )


def blocks(
    calls: Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any]]], *, ids: Ids
) -> list[Block]:
    """The data every successful look-up of an answer gives a card. Each look-up's blocks get its
    own prefix (k1_, k2_ ...), so two look-ups of the same kind never share a name."""
    found: list[Block] = []
    seen: set[tuple[str, str]] = set()
    for tool, args, result in calls:
        make = _BLOCKS.get(tool)
        if make is None or not usable(result):
            continue
        key = (tool, json.dumps(args, sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        try:
            made = make(args, result, ids)
        except Exception as exc:  # a look-up result must never break an answer
            logger.warning("a2ui data not built: %s", type(exc).__name__)
            continue
        if made and len(found) + len(made) <= MAX_BLOCKS:
            prefix = f"k{len(seen)}_"
            found += [replace(b, name=prefix + b.name) for b in made]
    return found


# --- a card laid out from fixed templates --------------------------------------------------------


class _Surface:
    """One card in the making: a flat list of components plus the data they are bound to."""

    def __init__(self, surface_id: str, kind: str) -> None:
        self.surface_id = surface_id
        self.kind = kind
        self.components: list[dict[str, Any]] = []
        self.data: dict[str, Any] = {}

    def add(self, component: str, **props: Any) -> str:
        cid = f"c{len(self.components) + 1}"
        self.components.append(
            {"id": cid, "component": component, **{k: v for k, v in props.items() if v is not None}}
        )
        return cid

    def bind(self, name: str, value: Any) -> dict[str, str]:
        self.data[name] = value
        return {"@path": f"/{name}"}

    def table(self, block: Block) -> str:
        return self.add("Table", columns=block.columns, rows=self.bind(block.name, block.data))

    def section(self, title: str, child: str, *, open_: bool = True) -> str:
        return self.add("Details", summary=title, child=child, open=open_)

    def button(self, label: str, question: str, ref: str) -> str:
        text = self.add("Text", text=label)
        return self.add(
            "Button",
            child=text,
            variant="outline",
            action={"event": follow_up_event(question, ref)},
        )

    def message(self, body: str) -> dict[str, Any]:
        root = {"id": "root", "component": "Card", "child": body}
        return {
            "version": VERSION,
            "createSurface": {
                "surfaceId": self.surface_id,
                "catalogId": CATALOG_ID,
                "components": [root, *self.components],
                "dataModel": self.data,
                "metadata": {"kind": self.kind},
            },
        }


Builder = Callable[[Mapping[str, Any], Mapping[str, Any], Ids, str], dict[str, Any] | None]


def _made(
    make: MakeBlocks, args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids
) -> dict[str, Block]:
    return {b.name: b for b in make(args, out, ids)}


def _count_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    made = _made(_count_blocks, args, out, ids)
    if not made:
        return None
    series = made["counts"].data
    s = _Surface(sid, "count")
    stats = [s.add("Stat", label=item["label"], value=str(item["value"])) for item in series]
    head = s.add(
        "Heading",
        text=made["counts"].title,
        eyebrow=made["scope"].data,
        subtitle=made["counted"].data,
    )
    parts = [head, s.add("Row", children=stats, wrap=True, gap=12)]
    if len(series) > 1:
        parts.append(s.add("BarChart", data=s.bind("counts", series), orientation="horizontal"))
    return s.message(s.add("Column", children=parts, gap=14))


def _list_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    made = _made(_list_blocks, args, out, ids)
    if not made:
        return None
    s = _Surface(sid, "list")
    head = s.add(
        "Heading", text="Cases", eyebrow="Read from the case records", subtitle=made["found"].data
    )
    form = s.add("FilterForm", form=s.bind("filter", made["filter"].data))
    return s.message(
        s.add(
            "Column",
            children=[
                head,
                s.table(made["cases"]),
                s.add("Divider"),
                s.add("Text", text="Look again with a filter", tone="muted"),
                form,
            ],
            gap=14,
        )
    )


def _case_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    case = out["case"]
    ref = str(case["case_ref"])
    s = _Surface(sid, "case")
    head = s.add(
        "Heading", text=ref, eyebrow=_t(case.get("copilot")), subtitle=_t(case.get("borrower"))
    )
    badges = [s.add("Badge", **b) for b in _case_badges(case)]
    stats = [s.add("Stat", **stat) for stat in _case_stats(out)]
    parts = [
        head,
        s.add("Row", children=badges, wrap=True, gap=8),
        s.add("Row", children=stats, wrap=True, gap=12),
    ]
    if facts := _case_facts(out):
        parts.append(s.add("Facts", items=facts))
    if checks := _case_checks(out):
        parts += [
            s.add("Text", text="Checks recorded", tone="muted"),
            s.add("Row", children=[s.add("Badge", **c) for c in checks], wrap=True, gap=8),
        ]
    for block in _case_tables(out):
        shown = block.name != "figures"
        title = f"{block.title} ({len(block.data)})"
        parts.append(s.section(title, s.table(block), open_=shown))
    actions = [s.add("CaseLink", caseRef=ref, caseId=ids.get(ref), label="Open the case")]
    actions.append(s.button("Show documents", follow_up_question(ref, "documents"), ref))
    parts += [s.add("Divider"), s.add("Row", children=actions, wrap=True, gap=8)]
    return s.message(s.add("Column", children=parts, gap=12))


def _documents_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    made = list(_made(_document_blocks, args, out, ids).values())
    if not made:
        return None
    ref = str(out["case_ref"])
    s = _Surface(sid, "documents")
    count = len(out["documents"])
    head = s.add("Heading", text="Documents", eyebrow=ref, subtitle=f"{count} on the file")
    parts = [head, s.table(next(b for b in made if b.name == "documents"))]
    for block in made:
        if block.name.startswith("values_"):
            parts.append(s.section(block.title, s.table(block), open_=False))
    actions = [
        s.add("CaseLink", caseRef=ref, caseId=ids.get(ref), label="Open the case"),
        s.button("Summarise the case", follow_up_question(ref, "summary"), ref),
    ]
    parts += [s.add("Divider"), s.add("Row", children=actions, wrap=True, gap=8)]
    return s.message(s.add("Column", children=parts, gap=12))


def _pipeline_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    made = _made(_pipeline_blocks, args, out, ids)
    if not made:
        return None
    ref = str(out["case_ref"])
    s = _Surface(sid, "pipeline")
    head = s.add("Heading", text="Pipeline", eyebrow=ref, subtitle=made["progress"].data)
    chart = s.add("Flowchart", data=s.bind("pipeline", made["pipeline"].data))
    actions = [
        s.add("CaseLink", caseRef=ref, caseId=ids.get(ref), label="Open the case"),
        s.button("Show status history", follow_up_question(ref, "history"), ref),
    ]
    return s.message(
        s.add(
            "Column",
            children=[head, chart, s.add("Row", children=actions, wrap=True, gap=8)],
            gap=12,
        )
    )


def _history_card(
    args: Mapping[str, Any], out: Mapping[str, Any], ids: Ids, sid: str
) -> dict[str, Any] | None:
    made = _made(_history_blocks, args, out, ids)
    if not made:
        return None
    ref = str(out["case_ref"])
    s = _Surface(sid, "history")
    head = s.add("Heading", text="Status history", eyebrow=ref, subtitle=made["changes"].data)
    line = s.add("Timeline", items=s.bind("history", made["history"].data))
    actions = [
        s.add("CaseLink", caseRef=ref, caseId=ids.get(ref), label="Open the case"),
        s.button("Summarise the case", follow_up_question(ref, "summary"), ref),
    ]
    return s.message(
        s.add(
            "Column",
            children=[head, line, s.add("Row", children=actions, wrap=True, gap=8)],
            gap=12,
        )
    )


def _policy_card(rules: Sequence[Mapping[str, Any]], sid: str) -> dict[str, Any] | None:
    """The policy rules an answer cites, each with its own text and where it comes from."""
    if not rules:
        return None
    s = _Surface(sid, "policy")
    count = f"{len(rules)} rule" + ("" if len(rules) == 1 else "s")
    parts = [
        s.add(
            "Heading",
            text="Personal loan policy",
            eyebrow="Rules this answer cites",
            subtitle=count,
        )
    ]
    for rule in rules:
        shown = [line for line in rule.get("lines", []) if _t(line)]
        held_back = len(rule.get("lines", [])) - len(shown)
        inner = [
            s.add(
                "Row",
                children=[
                    s.add("Badge", **_badge(rule.get("id"))),
                    s.add("Text", text=_t(rule.get("title"))),
                ],
                wrap=True,
                gap=8,
            ),
            *[s.add("Text", text=_t(line)) for line in shown],
        ]
        if held_back:
            inner.append(
                s.add("Text", text=f"{held_back} line(s) are not shown here.", tone="muted")
            )
        inner.append(s.add("Text", text=_t(rule.get("source")), tone="muted"))
        parts.append(s.add("Card", child=s.add("Column", children=inner, gap=6)))
    return s.message(s.add("Column", children=parts, gap=12))


_BUILDERS: dict[str, Builder] = {
    "count_cases": _count_card,
    "list_cases": _list_card,
    "case_summary": _case_card,
    "case_documents": _documents_card,
    "case_pipeline": _pipeline_card,
    "case_history": _history_card,
}


def policy_cards(
    calls: Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any]]],
    citations: Sequence[Mapping[str, Any]],
    *,
    prefix: str,
    taken: int = 0,
) -> list[dict[str, Any]]:
    """The policy card, when the answer looked up the policy and cites rules from it. A card of
    this kind is always laid out by code: it quotes the rules, so nothing may be paraphrased."""
    cards: list[dict[str, Any]] = []
    cited = [c for c in citations if c.get("type") == "policy"]
    if any(tool == "loan_policy" for tool, _, _ in calls) and taken < MAX_SURFACES:
        _keep(cards, surface_base(prefix), partial(_policy_card, cited), taken)
    return cards


def surface_base(prefix: str) -> str:
    return "s_" + re.sub(r"[^A-Za-z0-9]", "", prefix)


def build(
    calls: Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any]]],
    *,
    ids: Ids,
    citations: Sequence[Mapping[str, Any]],
    prefix: str,
) -> list[dict[str, Any]]:
    """The cards for one answer, from the look-ups that were run for it, laid out by fixed
    templates. This is what is shown when no model lays a card out (or its layout fails a check).

    ``calls`` are (tool, arguments, result); ``ids`` maps a case reference to the case ID, so a card
    can link to the case; ``citations`` are the answer's own, from which the policy card is made.
    A look-up that failed or found nothing gives no card, and a card that does not pass ``validate``
    is dropped: the answer's words are always there, the cards only add to them.
    """
    base = surface_base(prefix)
    cards: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for tool, args, result in calls:
        builder = _BUILDERS.get(tool)
        if builder is None or len(cards) >= MAX_SURFACES or not usable(result):
            continue
        key = (tool, json.dumps(args, sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        _keep(cards, base, partial(builder, args, result, ids))
    return cards + policy_cards(calls, citations, prefix=prefix, taken=len(cards))


def _keep(
    cards: list[dict[str, Any]],
    base: str,
    make: Callable[[str], dict[str, Any] | None],
    taken: int = 0,
) -> None:
    """Add the card ``make`` builds, if it builds one and the card passes ``validate``."""
    try:
        card = make(f"{base}_{len(cards) + taken + 1}")
    except Exception as exc:  # a card must never break an answer
        logger.warning("a2ui card not built: %s", type(exc).__name__)
        return
    if card is None:
        return
    if problems := validate(card):
        logger.warning("a2ui card dropped: %s", "; ".join(problems[:3]))
        return
    cards.append(card)
