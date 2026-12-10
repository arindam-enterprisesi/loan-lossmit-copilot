"""One case's evidence trail, as graph nodes and links. Pure: no Neo4j, no database, no network.

The rows come from ``trace_reader`` (which reads Postgres). This module decides what may enter the
graph, and the answer is: IDs, versions, timestamps and codes. Never a figure, a document line's
text, a name, a file name, or free text written by a person or a model. Evidence that Postgres
keeps as JSON is read through the allow-lists below, so a shape we do not know is skipped (and
counted), never copied.

Every link points toward the evidence or setting it rests on, so "why" is a walk along outgoing
links (``trace_walk``) and "what relied on this" is the same walk backwards.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

# Node labels. The loader formats these into Cypher, so they are checked against this list.
LABELS = (
    "Case",
    "Document",
    "Line",
    "AnalysisRun",
    "ConfigVersion",
    "Calculation",
    "Flag",
    "Finding",
    "Waterfall",
    "TimingItem",
    "Report",
    "AgentRun",
    "SignOff",
    "Outcome",
    "PolicyEvaluation",
    "Person",
    "Event",
    "CitedPassage",
)
# Nodes several cases may point at: merged by id, never deleted with a case.
SHARED = frozenset({"ConfigVersion", "CitedPassage", "Person"})

# Link types, likewise checked before they reach Cypher.
REL_TYPES = (
    "HAS_RUN",
    "HAS",
    "USED_CONFIG",
    "PRODUCED_IN",
    "IN",
    "RAISED_BY",
    "EVIDENCED_BY",
    "ON_LINE",
    "READS_LINE",
    "USES",
    "IN_DOC",
    "CITES",
    "DRAFTED_BY",
    "READ",
    "OF",
    "BY",
    "FOR",
    "BASED_ON",
    "ABOUT",
)
# Links "why" follows (outgoing only). HAS_RUN, HAS, OF, BY, FOR, ABOUT describe the case and
# what people did afterwards; they are not evidence.
EVIDENCE_LINKS = (
    "EVIDENCED_BY",
    "RAISED_BY",
    "IN",
    "READS_LINE",
    "USES",
    "ON_LINE",
    "IN_DOC",
    "CITES",
    "USED_CONFIG",
    "PRODUCED_IN",
    "DRAFTED_BY",
    "READ",
)

# What a person did that is worth a node: a correction, an override, a sign-off, an outcome.
EVENT_ACTIONS = frozenset(
    {
        "field.corrected",
        "field.confirmed",
        "field.rejected",
        "lm.condition_overridden",
        "lm.timing_dealt_with",
        "lm.event_corrected",
        "report.signed_off",
        "report.returned",
        "outcome.recorded",
        "outcome.reopened",
    }
)

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_PASSAGE = re.compile(r"^[a-z][a-z0-9-]*\.[A-Za-z0-9][A-Za-z0-9._-]*$")
_LINE_REF = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_CODE = re.compile(r"^[A-Za-z0-9_.@:-]{1,100}$")
# a settings name as people know it ("Sample Investor A"): letters, digits and a few separators
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.@:()/-]{0,99}$")
_DEPTH = 6


def is_passage_id(value: Any) -> bool:
    """A guideline passage id like ``fnma-svc.D2-3.2-01``; not a UUID, line ref or what-if."""
    return (
        isinstance(value, str)
        and not value.startswith("what_if.")
        and _PASSAGE.fullmatch(value) is not None
        and not _UUID.fullmatch(value)
    )


def _uuid(value: Any) -> str | None:
    return (
        str(value).lower()
        if isinstance(value, (str, uuid.UUID)) and _UUID.fullmatch(str(value))
        else None
    )


def _code(value: Any) -> str | None:
    text = getattr(value, "value", value)
    return str(text) if isinstance(text, str) and _CODE.fullmatch(text) else None


def _name(value: Any) -> str | None:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else None


def _stamp(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def _lines(document_id: Any, refs: Any) -> list[tuple[str, str]]:
    doc = _uuid(document_id)
    if doc is None or not isinstance(refs, list):
        return []
    return [(doc, r) for r in refs if isinstance(r, str) and _LINE_REF.fullmatch(r)]


def passage_ids_in(value: Any, _depth: int = 0) -> list[str]:
    """Every ``passage_id`` / ``passage_ids`` value anywhere in a JSON document (a report's
    sections, say). Nothing else in it is read."""
    found: list[str] = []
    if _depth > _DEPTH:
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "passage_id" and is_passage_id(item):
                found.append(item)
            elif key == "passage_ids" and isinstance(item, list):
                found += [p for p in item if is_passage_id(p)]
            else:
                found += passage_ids_in(item, _depth + 1)
    elif isinstance(value, list):
        for item in value:
            found += passage_ids_in(item, _depth + 1)
    return found


@dataclass(frozen=True)
class Trace:
    case_id: str
    case_ref: str
    nodes: list[dict[str, Any]]  # {"label", "id", "props"}
    links: list[dict[str, Any]]  # {"type", "from_label", "from_id", "to_label", "to_id", "props"}
    skipped: dict[str, int]  # evidence we could not turn into a link, by reason
    hash: str

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for n in self.nodes:
            out[n["label"]] = out.get(n["label"], 0) + 1
        out["links"] = len(self.links)
        out["skipped"] = sum(self.skipped.values())
        return out


@dataclass
class _Graph:
    case_id: str
    nodes: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    links: dict[tuple[str, str, str, str, str], dict[str, Any]] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)

    def node(self, label: str, ident: str, /, **props: Any) -> None:
        owned = {} if label in SHARED else {"case_id": self.case_id}
        clean = {k: v for k, v in props.items() if v is not None}
        self.nodes[(label, ident)] = {"label": label, "id": ident, "props": {**clean, **owned}}

    def has(self, label: str, ident: str) -> bool:
        return (label, ident) in self.nodes

    def link(self, rel: str, a: tuple[str, str], b: tuple[str, str], /, **props: Any) -> None:
        key = (rel, *a, *b)
        self.links[key] = {
            "type": rel,
            "from_label": a[0],
            "from_id": a[1],
            "to_label": b[0],
            "to_id": b[1],
            "props": {k: v for k, v in props.items() if v is not None},
        }

    def skip(self, why: str) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + 1


def _line_node(g: _Graph, document_id: str, ref: str) -> tuple[str, str]:
    ident = f"{document_id}#{ref}"
    g.node("Line", ident)
    if g.has("Document", document_id):
        g.link("IN_DOC", ("Line", ident), ("Document", document_id))
    return ("Line", ident)


def _cite(g: _Graph, source: tuple[str, str], passage: Any, **props: Any) -> None:
    if is_passage_id(passage):
        g.node("CitedPassage", passage)
        g.link("CITES", source, ("CitedPassage", passage), **props)


def _config(g: _Graph, run: tuple[str, str], row: dict[str, Any]) -> None:
    kind, name, version = _code(row.get("kind")), _name(row.get("name")), _name(row.get("version"))
    raw = row.get("hash")
    digest: str = raw if isinstance(raw, str) else ""
    if not (kind and name and version):
        g.skip("config_version")
        return
    ident = f"{kind}|{name}|{version}|{digest[:12]}"
    g.node(
        "ConfigVersion",
        ident,
        kind=kind,
        name=name,
        version=version,
        hash=digest[:64],
        label=_code(row.get("label")),
    )
    g.link("USED_CONFIG", run, ("ConfigVersion", ident))


def build(rows: dict[str, Any]) -> Trace:
    """One case's rows to a ``Trace``. ``rows`` is what ``trace_reader.read_case`` returns."""
    case = rows["case"]
    case_id = _uuid(case["id"]) or ""
    g = _Graph(case_id)
    me = ("Case", case_id)
    g.node(
        "Case",
        case_id,
        ref=_code(case.get("ref")),
        pillar=_code(case.get("pillar")),
        product=_code(case.get("product")),
    )

    for d in rows.get("documents", []):
        if doc := _uuid(d["id"]):
            g.node("Document", doc, doc_type=_code(d.get("doc_type")))
            g.link("HAS", me, ("Document", doc))

    for r in rows.get("runs", []):
        if run := _uuid(r["id"]):
            g.node(
                "AnalysisRun",
                run,
                feature=_code(r.get("feature")),
                status=_code(r.get("status")),
                finished_at=_stamp(r.get("finished_at")),
            )
            g.link("HAS_RUN", me, ("AnalysisRun", run))
            snapshot = r.get("config_versions")
            for kind, used in (snapshot if isinstance(snapshot, dict) else {}).items():
                if isinstance(used, dict):
                    _config(g, ("AnalysisRun", run), {**used, "kind": kind})
    for c in rows.get("config_links", []):
        if (run := _uuid(c.get("run_id"))) and g.has("AnalysisRun", run):
            _config(g, ("AnalysisRun", run), c)

    def produced(label: str, ident: str, run_id: Any) -> None:
        if (run := _uuid(run_id)) and g.has("AnalysisRun", run):
            g.link("PRODUCED_IN", (label, ident), ("AnalysisRun", run))

    calc_ids: set[str] = set()
    for c in rows.get("calculations", []):
        if cid := _uuid(c["id"]):
            calc_ids.add(cid)
            g.node(
                "Calculation",
                cid,
                name=_code(c.get("name")),
                unit=_code(c.get("unit")),
                run_id=_uuid(c.get("run_id")),
            )
            produced("Calculation", cid, c.get("run_id"))
    for c in rows.get("calculations", []):
        cid = _uuid(c["id"])
        if cid is None:
            continue
        # evidence: [{document_id, field, line_ids}, {calculation_id, name}, ...]
        for e in c.get("evidence") or []:
            if not isinstance(e, dict):
                g.skip("calculation_evidence")
                continue
            lines = _lines(e.get("document_id"), e.get("line_ids"))
            other = _uuid(e.get("calculation_id"))
            if lines:
                for doc, ref in lines:
                    g.link("READS_LINE", ("Calculation", cid), _line_node(g, doc, ref))
            elif other in calc_ids and other != cid:
                g.link("USES", ("Calculation", cid), ("Calculation", other))
            else:
                g.skip("calculation_evidence")  # a loan record, a hardship item: not a link yet

    flag_ids: set[str] = set()
    for f in rows.get("flags", []):
        if fid := _uuid(f["id"]):
            flag_ids.add(fid)
            g.node(
                "Flag",
                fid,
                code=_code(f.get("code")),
                severity=_code(f.get("severity")),
                status=_code(f.get("status")),
                run_id=_uuid(f.get("run_id")),
            )
            produced("Flag", fid, f.get("run_id"))
            ev = f.get("evidence") if isinstance(f.get("evidence"), dict) else {}
            refs = [ev] + [x for x in ev.get("refs", []) if isinstance(x, dict)]
            seen = False
            for item in refs:
                for doc, ref in _lines(
                    item.get("document_id") or f.get("document_id"), item.get("line_ids")
                ):
                    g.link("ON_LINE", ("Flag", fid), _line_node(g, doc, ref))
                    seen = True
            if not seen and (f.get("evidence") or f.get("document_id")):
                g.skip("flag_evidence")

    report_ids: set[str] = set()
    for rep in rows.get("reports", []):
        if rid := _uuid(rep["id"]):
            report_ids.add(rid)
            g.node(
                "Report",
                rid,
                kind=_code(rep.get("kind")),
                version=rep.get("version") if isinstance(rep.get("version"), int) else None,
                status=_code(rep.get("status")),
                run_id=_uuid(rep.get("run_id")),
            )
            produced("Report", rid, rep.get("run_id"))
            for p in dict.fromkeys(passage_ids_in(rep.get("sections"))):
                _cite(g, ("Report", rid), p)

    for fd in rows.get("findings", []):
        if (fid := _uuid(fd["id"])) is None:
            continue
        g.node("Finding", fid, priority=_code(fd.get("priority")))
        if (rid := _uuid(fd.get("report_id"))) in report_ids:
            g.link("IN", ("Finding", fid), ("Report", str(rid)))
        if (flag := _uuid(fd.get("flag_id"))) in flag_ids:
            g.link("RAISED_BY", ("Finding", fid), ("Flag", str(flag)))
        for e in fd.get("evidence") or []:
            if not isinstance(e, dict):
                g.skip("finding_evidence")
                continue
            kind, target = e.get("type"), _uuid(e.get("id"))
            if kind == "calculation" and target in calc_ids:
                g.link("EVIDENCED_BY", ("Finding", fid), ("Calculation", str(target)))
            elif kind == "flag" and target in flag_ids:
                g.link("EVIDENCED_BY", ("Finding", fid), ("Flag", str(target)))
            elif kind == "document" and (lines := _lines(e.get("document_id"), e.get("line_ids"))):
                for doc, ref in lines:
                    g.link("EVIDENCED_BY", ("Finding", fid), _line_node(g, doc, ref))
            elif kind == "rule":
                continue  # the rule is the flag's code, already on the flag node
            else:
                g.skip("finding_evidence")

    for w in rows.get("waterfall", []):
        run, option = _uuid(w.get("run_id")), _code(w.get("option"))
        if not (run and option):
            continue
        wid = f"{run}|{option}"
        g.node(
            "Waterfall",
            wid,
            option=option,
            status=_code(w.get("status")),
            original_status=_code(w.get("original_status")),
            rule_set_version=_code(w.get("rule_set_version")),
            overridden=bool(w.get("overridden")),
            run_id=run,
        )
        produced("Waterfall", wid, run)
        for cond in w.get("conditions") or []:
            if isinstance(cond, dict):
                _cite(
                    g,
                    ("Waterfall", wid),
                    cond.get("passage_id"),
                    condition_id=_code(cond.get("id")),
                    status=_code(cond.get("status")),
                )

    config_rows = rows.get("timing_configs", [])
    for t in rows.get("timing_items", []):
        if tid := _uuid(t["id"]):
            g.node(
                "TimingItem",
                tid,
                rule_id=_code(t.get("rule_id")),
                rules_version=_code(t.get("rules_version")),
            )
            g.link("HAS", me, ("TimingItem", tid))
            _cite(g, ("TimingItem", tid), t.get("passage_id"))
            match = [c for c in config_rows if c.get("version") == t.get("rules_version")]
            if len(match) == 1:
                _config(g, ("TimingItem", tid), match[0])
            else:
                g.skip("timing_config")  # none, or two with the same version: not guessed

    agents_of: dict[tuple[str | None, Any], list[str]] = {}
    for a in rows.get("agent_runs", []):
        if aid := _uuid(a["id"]):
            run = _uuid(a.get("run_id"))
            agents_of.setdefault((run, a.get("agent")), []).append(aid)
            g.node(
                "AgentRun",
                aid,
                agent=_code(a.get("agent")),
                prompt_id=_code(a.get("prompt_id")),
                model=_code(a.get("model")),
                provider=_code(a.get("provider")),
                attempt=a.get("attempt") if isinstance(a.get("attempt"), int) else None,
                run_id=run,
            )
            for rep in rows.get("reports", []):
                if run and _uuid(rep.get("run_id")) == run and (rid := _uuid(rep["id"])):
                    g.link("DRAFTED_BY", ("Report", rid), ("AgentRun", aid))
    for t in rows.get("tool_calls", []):
        for aid in agents_of.get((_uuid(t.get("run_id")), t.get("agent")), []):
            for ref in t.get("evidence_refs") or []:
                if is_passage_id(ref):
                    g.node("CitedPassage", ref)
                    g.link("READ", ("AgentRun", aid), ("CitedPassage", ref))
                elif (cited := _uuid(ref)) in calc_ids:
                    g.link("READ", ("AgentRun", aid), ("Calculation", str(cited)))

    for ev in rows.get("evaluations", []):
        if eid := _uuid(ev["id"]):
            g.node(
                "PolicyEvaluation",
                eid,
                mode=_code(ev.get("mode")),
                pack_version=_code(ev.get("pack_version")),
                pack_hash=ev.get("pack_hash") if isinstance(ev.get("pack_hash"), str) else None,
            )
            g.link("HAS", me, ("PolicyEvaluation", eid))

    def person(value: Any) -> tuple[str, str] | None:
        if ident := _uuid(value):
            g.node("Person", ident)
            return ("Person", ident)
        return None

    for s in rows.get("sign_offs", []):
        if (sid := _uuid(s["id"])) and (rid := _uuid(s.get("report_id"))) in report_ids:
            g.node(
                "SignOff",
                sid,
                stage=_code(s.get("stage")),
                outcome=_code(s.get("outcome")),
                role=_code(s.get("role")),
                signed_at=_stamp(s.get("signed_at")),
                report_version=s.get("report_version")
                if isinstance(s.get("report_version"), int)
                else None,
            )
            g.link("OF", ("SignOff", sid), ("Report", str(rid)))
            if who := person(s.get("signed_by")):
                g.link("BY", ("SignOff", sid), who)

    for o in rows.get("outcomes", []):
        if (oid := _uuid(o["id"])) and (rid := _uuid(o.get("report_id"))) in report_ids:
            g.node(
                "Outcome",
                oid,
                outcome=_code(o.get("outcome")),
                created_at=_stamp(o.get("created_at")),
            )
            g.link("FOR", ("Outcome", oid), ("Report", str(rid)))
            if (ev := _uuid(o.get("evaluation_id"))) and g.has("PolicyEvaluation", ev):
                g.link("BASED_ON", ("Outcome", oid), ("PolicyEvaluation", ev))
            if who := person(o.get("recorded_by")):
                g.link("BY", ("Outcome", oid), who)

    by_id = {ident: label for (label, ident) in g.nodes}
    for e in rows.get("events", []):
        action = e.get("action")
        if action not in EVENT_ACTIONS or not isinstance(e.get("id"), int):
            continue
        eid = f"audit-{e['id']}"
        g.node("Event", eid, action=action, at=_stamp(e.get("at")))
        g.link("HAS", me, ("Event", eid))
        target = _uuid(e.get("entity_id"))
        if target in by_id:
            g.link("ABOUT", ("Event", eid), (by_id[str(target)], str(target)))
        if who := person(e.get("actor_id")):
            g.link("BY", ("Event", eid), who)

    nodes = sorted(g.nodes.values(), key=lambda n: (n["label"], n["id"]))
    links = sorted(g.links.values(), key=lambda x: (x["type"], x["from_id"], x["to_id"]))
    body = {"case": case_id, "nodes": nodes, "links": links}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    return Trace(case_id, str(_code(case.get("ref")) or ""), nodes, links, g.skipped, digest)
