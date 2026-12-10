"""The fixed Cypher the case trail runs. Read-only; the only values put into the text are an
integer hop count (checked) and relationship names from a fixed list. Everything else is a
parameter. No model writes Cypher."""

from __future__ import annotations

from app.services.graph.trace_builder import EVIDENCE_LINKS

_FOLLOW = "|".join(EVIDENCE_LINKS)

# Everything a finding, flag, calculation, waterfall option, timing item or report rests on.
WHY = """
MATCH (s:Trace {id: $id})
MATCH path = (s)-[:{follow}*0..{hops}]->(n)
WITH n, min(length(path)) AS hops
RETURN [l IN labels(n) WHERE l <> 'Trace'][0] AS label, n.id AS id, hops,
       properties(n) AS props
ORDER BY hops, label, id
"""

# What people did with those reports.
SIGN_OFFS = """
MATCH (r:Report) WHERE r.id IN $ids
OPTIONAL MATCH (so:SignOff)-[:OF]->(r)
OPTIONAL MATCH (o:Outcome)-[:FOR]->(r)
RETURN r.id AS report_id, r.version AS version, r.status AS status,
       collect(DISTINCT properties(so)) AS sign_offs, collect(DISTINCT properties(o)) AS outcomes
ORDER BY version
"""

# What relied on a guideline passage: waterfall options, timing items, reports and agent runs
# that cite or read it, and the reports from the same analysis run with their sign-offs.
_IMPACT_TAIL = """
MATCH (c:Case {id: x.case_id})
OPTIONAL MATCH (r:Report) WHERE x.run_id IS NOT NULL AND r.run_id = x.run_id
OPTIONAL MATCH (so:SignOff)-[:OF]->(r)
RETURN c.ref AS case_ref, c.pillar AS pillar, [l IN labels(x) WHERE l <> 'Trace'][0] AS via,
       x.id AS via_id, r.id AS report_id, r.kind AS report_kind, r.version AS version,
       r.status AS status, count(so) AS sign_offs
ORDER BY sign_offs DESC, case_ref, version
"""

IMPACT_PASSAGE = "MATCH (x:Trace)-[:CITES|READ]->(p:CitedPassage {id: $id})" + _IMPACT_TAIL

# A settings version in use: an analysis run (or a timing item) that used it.
IMPACT_CONFIG = (
    "MATCH (x:Trace)-[:USED_CONFIG]->"
    "(k:ConfigVersion {kind: $kind, name: $name, version: $version})"
    + _IMPACT_TAIL.replace(
        "x.run_id IS NOT NULL AND r.run_id = x.run_id", "x:AnalysisRun AND r.run_id = x.id"
    )
)

IMPACT_PROMPT = "MATCH (x:AgentRun {prompt_id: $prompt})" + _IMPACT_TAIL

# A policy pack: the evaluations that used it, and the reports a person recorded an outcome on.
IMPACT_POLICY_PACK = """
MATCH (e:PolicyEvaluation) WHERE e.pack_hash = $pack OR e.pack_version = $pack
MATCH (c:Case {id: e.case_id})
OPTIONAL MATCH (o:Outcome)-[:BASED_ON]->(e)
OPTIONAL MATCH (o)-[:FOR]->(r:Report)
OPTIONAL MATCH (so:SignOff)-[:OF]->(r)
RETURN c.ref AS case_ref, c.pillar AS pillar, 'PolicyEvaluation' AS via, e.id AS via_id,
       r.id AS report_id, r.kind AS report_kind, r.version AS version, r.status AS status,
       count(so) AS sign_offs
ORDER BY sign_offs DESC, case_ref, version
"""

# Citations to passage ids the rulebook no longer has (needs the rulebook loaded).
DANGLING = """
MATCH (p:CitedPassage) WHERE NOT EXISTS { MATCH (g:Passage {id: p.id}) }
MATCH (x:Trace)-[:CITES|READ]->(p)
MATCH (c:Case {id: x.case_id})
RETURN p.id AS passage_id, collect(DISTINCT c.ref) AS cases,
       collect(DISTINCT [l IN labels(x) WHERE l <> 'Trace'][0]) AS via
ORDER BY passage_id
"""

RULEBOOK_LOADED = "MATCH (m:RulebookMeta {id: 'rulebook'}) RETURN count(m) AS n"
META = "MATCH (m:TraceMeta {case_id: $case_id}) RETURN m.hash AS hash"


def why(max_hops: int = 6) -> str:
    if not isinstance(max_hops, int) or not 1 <= max_hops <= 8:
        raise ValueError("max_hops must be an integer from 1 to 8")
    return WHY.replace("{follow}", _FOLLOW).replace("{hops}", str(max_hops))
