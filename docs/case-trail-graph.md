# Case trail graph

A derived, read-only Neo4j copy of what one case's results rest on. It answers two questions a
reviewer, QC analyst or examiner asks, and that nothing else in the project answers in one place:

1. **Why:** for a finding, flag, calculation, waterfall option, timing item or report, what is the
   chain behind it? Source document line, calculation, the rule or guideline passage, the settings
   versions, the agent run and prompt, and what people did with the report afterwards.
2. **Impact:** when a guideline passage, rule set, prompt or policy pack changes, which cases and
   reports relied on it, and which of those reports a person has already signed off?

Postgres stays the source of truth. The graph is rebuilt from it, nothing depends on it, and only
`backend/app/services/graph/` imports the driver. The guideline graph (`docs/rag-pipeline.md`)
lives in the same database under other labels; the two meet only by passage id at query time.

## Use cases

| Who | Question | Command |
|---|---|---|
| Loss mitigation reviewer before sign-off | What does option "forbearance" rest on? | `trace why LM-0001 <waterfall id>` |
| Compliance QC, Regulation X timing | Which rule and which version set the 1024.41 clock, and who acted? | `trace why LM-0001 <timing item id>` |
| Underwriting reviewer | Why was flag `DI-CHK-02` raised? | `trace why LP-0001 <flag id>` |
| Rules owner, model risk | Which cases relied on this passage / rule set / prompt / policy pack? | `trace impact --passage …` (`--rule-set kind:name:version`, `--prompt`, `--policy-pack`) |
| Corpus owner after renumbering | Which cases cite a passage id that no longer exists? | `trace impact --dangling` |

`trace why` reads the case from Postgres and walks it in memory, so it needs no Neo4j; add `--neo4j`
to read the copy. `trace impact` looks across cases, so it needs the copy: load it first.

```bash
# from backend/, with .env loaded and Postgres and Neo4j up
uv run python -m app.services.graph.rebuild --rulebook --all-cases   # or --case LM-0001
uv run python -m app.services.graph.rebuild --case LM-0001 --dry-run --dump   # nodes as JSON, no Neo4j
uv run python -m app.services.graph.trace list LM-0001                # ids you can ask about
uv run python -m app.services.graph.trace why LM-0001 <id>
uv run python -m app.services.graph.trace impact --dangling
```

In Neo4j Browser (`http://localhost:7474`): `MATCH (c:Case {ref:'LM-0001'})-[*1..3]-(n) RETURN c, n`.

## What is in it

Every link points toward the evidence or setting a result rests on, so "why" is a walk along outgoing
links and "what relied on this" is the same walk backwards.

| Node | Holds |
|---|---|
| Case, Document, Line | id, ref, pillar, product, document type; a line is `<document id>#<line ref>` |
| AnalysisRun, ConfigVersion | feature, status, time; settings kind, name, version, label, hash |
| Calculation, Flag, Finding | id and name, unit; code, severity, status; priority |
| Waterfall, TimingItem | option, status, rule set version; rule id, rules version |
| Report, AgentRun | kind, version, status; agent, prompt id, model, provider |
| SignOff, Outcome, Person | stage, outcome, role, time; the outcome a person recorded; user id only |
| PolicyEvaluation, Event, CitedPassage | pack version and hash; an allow-listed action and time; a passage id |

Links: `PRODUCED_IN`, `USED_CONFIG`, `READS_LINE`, `USES`, `ON_LINE`, `EVIDENCED_BY`, `RAISED_BY`,
`IN`, `CITES`, `DRAFTED_BY`, `READ` (what an agent's tools read), and the case side `HAS_RUN`, `HAS`,
`OF` (sign-off of a report), `FOR`, `BY`, `BASED_ON`, `ABOUT`.

## What is never in it

Ids, versions, timestamps and codes only. Not a figure (`calculations.value`, `working`, `formula`,
`inputs`), not a field value, not a document line's text, not a name, file name, email or case title,
not any free text a person or a model wrote (findings' detail, notes, reasons, agent output, tool
arguments and summaries), not `audit_events.before/after/reason`, not a due date. Passage headings are
not copied either: some hold decision wording ("Denial of loan modification options"). The reader
selects named columns only; the builder reads JSON evidence through allow-lists and counts what it
skips. Tests check the built graph for a borrower name, amounts, free text and decision words, on
synthetic rows and on Angela's whole run.

No node suggests or predicts an outcome. The graph records that a person signed off a report (stage,
reviewed or returned) and, for Pillar 1, the outcome that person recorded. Loss mitigation has no
outcome table, so its trail ends at the sign-off.

## How it is built

`trace_reader.py` (Postgres, named columns) to `trace_builder.py` (pure; deterministic, hashed) to
`trace_loader.py` (replaces one case's nodes when its hash changed, merges shared nodes; the
rulebook loader's wipe is now limited to rulebook labels so it cannot delete a trail). Queries are
fixed Cypher in `trace_queries.py`; `trace_walk.py` is the same walk in memory, and a live test checks
the two agree.

## Known limits

- **Passage text and version are not stored per run.** The graph records "case X cited passage P"
  and the settings versions the run used, not the text P had then. Impact therefore finds who cited
  P; it cannot say whether a change to P matters. `--dangling` still catches a citation to an id that
  has gone.
- **Some evidence is not a link yet** and is counted, not hidden: calculation evidence that points to
  a loan record or a hardship item, a finding's checklist item, a flag whose evidence has no line.
  `rebuild --dry-run` prints the count as `skipped=`.
- **Field evidence is by name,** so a calculation links to the document lines it read, not to a
  field row; finding labels such as `F1` are not stored, so ask by id (`trace list`).
- **Extraction runs are not in the graph,** so `--prompt` covers the agents' prompts only.
- **No tenant isolation in the copy.** The data is synthetic; a real deployment would need it.
- **A stored case is a snapshot.** Rebuild after a run, a sign-off or a correction (`--force`
  rebuilds regardless of the hash). Nothing rebuilds it automatically yet.
