# Architecture (v1.0-rc, 25 Nov 2026)

A demo copilot for mortgage professionals. Two pillars: loan processing and underwriting (Pillar 1,
Daniel Reyes) and loss mitigation (Pillar 2, Angela Whitfield). All data is synthetic. The rules in
`CLAUDE.md` shape every part: code does the arithmetic, every finding links to evidence, people make
every decision, every setting is versioned and labelled, document text is data, corrections never
overwrite, and only `backend/app/llm` talks to a model provider.

## Runtime

```mermaid
flowchart LR
  UI["Next.js (frontend/)<br/>/api/proxy adds the token"] -->|REST /api/v1| API["FastAPI (backend/app/api)"]
  API --> DB[("Postgres + pgvector<br/>runs, calculations, flags,<br/>reports, audit")]
  API -->|enqueue| Q[("Redis")]
  Q --> W["arq worker (backend/app/worker.py)"]
  W --> DB
  API --> N4[("Neo4j: derived copy of guideline<br/>links and case trails, read-only")]
  API --> S3[("S3: documents, page images")]
  W --> S3
  W --> GW["LLM Gateway (backend/app/llm)"]
  API --> GW
  GW --> P1["Claude API"] & P2["Claude on Bedrock"] & P3["Gemini / OpenAI (LangChain)"]
```

| Layer | Where | Owner |
| --- | --- | --- |
| Screens | `frontend/` (Next.js 15, mock data or the real API through `/api/proxy`) | Amogh |
| API, services, database | `backend/app/api`, `services`, `db`, settings in `backend/config` | Abhay |
| Model calls, prompts, retrieval, agents | `backend/app/llm`, `prompts`, `rag`, `agents` | Arindam |
| Contract | `contracts/openapi.yaml` (every served path; a test keeps it so) | Arindam |

## Where AI is used, and where it is not

| Step | AI does | Code does (and checks) |
| --- | --- | --- |
| Classify a document (F1) | picks one type from the registry, cites lines | validates the type, falls back to review |
| Read a document (`extract@1`) | copies each field as printed, with line IDs | normalises amounts and dates, runs the arithmetic checks (`DI-CHK-*`), flags conflicts |
| Label transactions (F3) | one category per transaction | every total, deposit test and ratio |
| Read the hardship letter (F7) | profile with short quotes | verifies every quote against the letter's lines |
| Explain income flags (F2) | possible explanations, "possible — to be confirmed" | every figure must be one it was given |
| Guideline answer (F5) | short sentences citing retrieved passages (in hybrid search, an embedding model also turns passages and the question into vectors) | retrieval, ranking, thresholds, and removal of any sentence whose citation, quote or figure fails |
| Underwriting copilot (F6) | Researcher questions, Writer narrative, Critic reading check | findings, snapshot, priorities, final guardrails |
| LM recommendation (F8) | the same three agents explain the result | every rule, the waterfall and the lender view |

Every model call goes through `app.llm.gateway` (`run(task, prompt_id, variables, output_model)`): the
provider and model per task come from `backend/config/llm.yaml`, the output is validated against a
strict schema (one retry with the validation error), and the log line holds IDs and token counts,
never document text. Each prompt tells the model that its inputs are data, and `clean_text` stops any
input from closing the tag it sits in (`tests/llm/test_prompt_injection.py`).

An agent that needs tools uses `Gateway.step(task, prompt_id, variables, tools, history=...)`: one turn
in which the model asks for tools or answers in text, on all four providers (`ToolSpec`, `ToolCall`
and `ToolResult` in `app/llm/types.py`). The caller runs the tools, adds the results with
`StepResult.extend` and calls again, so it owns the loop, its step budget and every check on a tool's
arguments and results. `step` has no schema and no retry, and the log line adds the names of the tools
called, never their arguments. The schema-checked answer is still a separate `run` call, because
Claude cannot force a tool and providers differ on combining tools with a response schema.

## The agents (Features 6 and 8)

```mermaid
flowchart LR
  D["Dossier (code)<br/>stored figures + working,<br/>open flags, checklist gaps"] --> F["Findings + snapshot (code)"]
  F --> S["Supervisor<br/>plans the research"]
  S --> R["Sub-agents with tools, side by side<br/>guideline researcher, what-if analyst"]
  R --> V{"Gaps?<br/>(code finds them)"}
  V -- "one follow-up round" --> S
  V --> M["Merge (code)<br/>every claim checked"]
  M --> Wr["Writer<br/>narrative only"]
  Wr --> C{"Critic with tools<br/>code checks, then reading check"}
  C -- "fixes (once)" --> Wr
  C --> G["Guardrails (code)<br/>remove what still fails"]
  G --> RW["report_writer.write_report<br/>(draft for a person)"]
```

Loss mitigation keeps the classic Researcher (the fixed Regulation X questions through the guideline
assistant). The underwriting copilot uses the graph above unless `graph.agentic_underwriting` is
off in `config/agents.yaml`, which brings back the fixed questions.

The steps are a LangGraph graph (`app/agents/graph.py`) with typed state that holds plain data only
(outputs, checks, the plan and the results; the database session and the gateway travel in a
context, never in the state: `app/agents/state.py`). Each agent's work is a plain function
(`app/agents/workflow.py`, `app/agents/subagents.py`). After every step the graph saves a checkpoint
in our own tables (`agent_checkpoints`, behind tenant security; `app/agents/checkpoint.py`), the
thread being the analysis run, so a stopped run can carry on (`resume=True`) without asking the model
again for work it already did. Each step also tells the job row its stage, which is what the frontend
polls.

**Inputs first.** The agents read stored results only, so before a new underwriting report the worker
runs the analyses it is built on that are missing or stale (`app/agents/prerequisites.py`,
`inputs` in `config/agents.yaml`): income, credit, then assets (which reads the other two), each as
its own job with the same audit record as one a person started. An analysis is stale if a document
was added, read again or corrected, the loan scenario or a labelled statement line changed (assets),
an analysis it reads is newer, or its settings changed since it started. If no document has been
read yet the job fails with that reason, because nothing can be analysed; document processing is
never started from here. An analysis that fails does not stop the others, and what the stage ran is
kept in the report's `guardrail_results.inputs`. A re-run of one agent and the loss mitigation
agents skip this stage.

**One run at a time per case.** Starting a report (or re-running an agent) while the case's agents
job is queued or running answers with that job and starts nothing new, so pressing Run again cannot
pile up runs. A job that has reported no progress for `jobs.active_window_seconds` is taken to be
lost, so a crashed worker blocks a case only that long. As a second guard, `ensure_inputs` takes a
Postgres advisory lock for the case, so two jobs that do reach the analyses run them one after the
other and the second finds them fresh. Each step of a run reports its stage and progress to the job
row; the frontend follows the job (`GET /jobs/{id}`) and shows the step and a progress bar, because
the latest report is still the previous one until the new one is written.

**Supervisor and sub-agents.** The Supervisor sees only the findings code built and decides which
need research and which sub-agent does it: a *guideline researcher* (searches the index with
`search_passages`/`get_passage`, then reports) or a *what-if analyst* (tries changes with `what_if`,
then describes the scenarios). The sub-agents of a round run side by side
(`graph.research_concurrency`); the one database session is shared under a lock. Only if code finds a
finding that no passage supports, and a round is left (`graph.research_rounds`), does the Supervisor
decide on one follow-up. Code owns the rest: a plan is cut to known findings, no repeats and a task
limit, and an empty or unusable plan, or a Supervisor that fails, becomes the fixed questions.

**Code checks every claim before it reaches the report** (`app/agents/research.py`): a reference
survives only if a tool returned its passage in this run, its quotation is an exact piece of that
passage and its figures are the passage's own; a what-if scenario only if its figures are the tool's
(each numbered `what_if.<n>.<name>`, with its working) and it uses no other number. Whatever is
removed is listed in the report's `guardrail_results.research` with the reason, together with the
plan that ran, the gaps and the failed tasks. What-if scenarios are shown in the report as scenarios
computed by code, never as stored results. The Critic has `lookup_evidence` and `check_wording`; the
code checks still run first and a "pass" with code issues is a "fix".

A failed sub-agent leaves only its part out; if every sub-agent fails, the research is "not
available" and the report still completes.

### Tools and context

An agent that needs data asks for a tool (`app/agents/tools/`): a typed, read-only function of the
case that returns text for the model, the same as plain data with its working, the evidence it came
from and any figures it computed. The tools are `search_passages` and `get_passage` (the guideline
index), `what_if` (the stored asset analysis with changes tried; all arithmetic is the service's, in
code), `lookup_evidence` (a stored result, checklist item or flag by ref) and `check_wording` (the
same decision-word and figure checks the final guardrails run). `execute` never raises: an unknown
tool, bad arguments or a failure come back as an error result the model can read, so one bad call
cannot stop a run. A passage ID only becomes citable once a tool has returned it
(`ToolContext.retrieved`), and a figure a tool computed is allowed in the report
(`computed_numbers`) beside the stored ones.

`run_tool_loop` (`app/agents/tool_loop.py`) drives `Gateway.step`: it enforces the step budget, answers
a repeated call or too many calls in one turn with an error, and records every call that ran in
`agent_tool_calls` (arguments are IDs and parameters, never document text; `check_wording` keeps only
the length of the text). The schema-checked answer is a separate gateway call afterwards.

`app/agents/context.py` decides what each agent is shown: blocks cut at whole lines to a budget, a
finding's own slice of the dossier, code-rendered working notes that carry results between steps, and
the tool results for the final call. Everything from a document or a tool goes through `clean_text`.
The budgets (tool steps per agent, result sizes, block sizes) are in `config/agents.yaml`, versioned and
labelled `illustrative`.

Each agent's output is stored in `agent_runs`, so one agent can be re-run alone and writes the next
report version on the same run. A failed agent leaves its section "not available"; the report still
completes. For Pillar 2 the rules engine (`services/rules_engine.py`) has already decided every
condition and computed the lender view; the agents explain it and add Regulation X provisions with
the case's facts to check.

## Guideline retrieval (Feature 5)

Sources are Markdown files in `data/sources/` (one passage per section, ID `<source>.<section>`),
plus the seeded Sample Investor A passages. Regulation X (12 CFR 1024.35, .36, .39, .40, .41) is the
eCFR text and labelled authoritative; everything else is an illustrative paraphrase. Passages carry
topics and links, checked by `python -m app.rag.lint`. There are two ways to find
passages, chosen by `retrieval` in `backend/config/rag.yaml`. **It is `hybrid` since 2026-12-03, as a
demo setting**: it was switched on before a person reviewed the reworded question set and before the
cut-off (`min_similarity`, now 0.30) was tuned, so the conditions under Evaluation are not yet shown to
hold.

| Search | How | Where |
| --- | --- | --- |
| Direct section | a section number named in the question | `app/rag/store.py` |
| Keyword (BM25) | in code; a passage must carry `min_coverage` of the question's term weight | `app/rag/store.py` |
| Meaning | cosine similarity of embeddings (`embeddings` in `llm.yaml`: Titan Text v2 on Bedrock, 1024 values), from `min_similarity` up | `app/rag/meaning.py` |

`RagStore.search()` is keyword search alone. Everything that answers a question calls
`RagStore.retrieve()` (the assistant, the `ask` command, the classic Researcher and the guideline
researcher's `search_passages`; `tests/rag/test_search_callers.py` keeps it so).

**Combining them** (`app/rag/hybrid.py`) is reciprocal rank fusion: a passage scores
`weight / (rrf_k + rank)` in each ranking it is in. Named sections come first. Every passage keyword
search returns is kept, and passages found only by meaning fill the places left up to `top_k`, so
hybrid search cannot lose a keyword result. A question with no search words and no section is not
embedded. Only the question is sent to be embedded, never a case fact.

**Preparing the passages.** In hybrid mode the API and the worker prepare the vectors in the
background at startup. They are stored in `rag_chunks` (migration 0034, pgvector) with a hash of the
text and the model name, so only a changed passage or a new model embeds again; an advisory lock
stops two processes doing the same work. Searches compare the vectors in memory. Meaning search
starts only when every loaded passage has a current vector. When nothing needs preparing, one passage
is sent as a throwaway query, because the first call to the service in a new process is slow.

**When meaning search cannot run**, the result is exactly the keyword result and the record says
`keyword_only` with one reason: `disabled`, `not_prepared`, `preparing`, `service_error`, `timeout`
or `model_mismatch`. Nothing is raised to the person asking. A later search starts one new
preparation once `retry_after_seconds` has passed, or at once when the configured model changed,
without waiting for it. The times, cut-off and weights are in `rag.yaml`, labelled `illustrative`.

**Aliases and linked passages** (guideline-graph-rag). Before searching, an alias from
`data/sources/concepts.yaml` is replaced by the phrase the guides use ("DTI" becomes "debt-to-income
ratio"). After ranking, `retrieve()` adds passages linked to the hits (overrides, implements, refers
to, supersedes, parent, and the passages of a matched concept), at most `expand_limit` and only from
the question's source set. The links are read from memory (`app/rag/links.py`) or from a Neo4j copy
(`app/services/graph/`, when `NEO4J_URI` is set), with memory as the fallback. Neo4j is a derived,
read-only copy rebuilt from `data/sources`; nothing depends on it, and only `app/services/graph`
imports its driver (`tests/llm/test_provider_isolation.py`). See `docs/rag-pipeline.md`.

**Case trail graph.** The same Neo4j database also holds a derived copy of one case's evidence trail
(ids, versions, timestamps and codes only), built from Postgres by `python -m
app.services.graph.rebuild --case LM-0001`. `python -m app.services.graph.trace why` shows what a
finding, flag, calculation, waterfall option or timing item rests on; `trace impact` shows which cases
and reports relied on a passage, rule set, prompt or policy pack, and `--dangling` finds citations to
passage ids that no longer exist. No API route or screen reads it yet. See `docs/case-trail-graph.md`.

**Records.** Each retrieval records the mode, reason, model, settings version and, per passage, how
it was found (`section`, `words`, `meaning`), its keyword score, similarity and fused score. The
assistant's goes to the `guideline.asked` audit event beside the question, the removed sentences and
feedback, and the classic Researcher's to `searches` in its `agent_runs` output. The agentic
researcher's tool trail holds the mode and, per passage, how it was found and its scores. The API
response is unchanged. Logs hold IDs, counts and error class names only.

**Evaluation** (`python -m app.rag.evaluate`, `--mode all`, `--sweep`): 16 fixed questions and a set
of reworded ones (`app/rag/eval_reworded.yaml`). The conditions for switching hybrid on are in
`specs/001-hybrid-guideline-search/spec.md` (SC-001 to SC-003 and user story 1); an uncovered
question must still retrieve nothing. Until a person fills in the reviewer and date in the reworded
file, its figures say `unreviewed` and no setting is chosen from them.

**Departures from the Feature Design.** 5.4 and 5.5 describe finding passages by embeddings alone;
here keyword search stays beside them, because section numbers and exact terms must keep working and
the assistant must keep working without the embedding service (agreed with Amogh, 2026-12-02). 5.7
names a local vector library; the vectors are stored in Postgres with pgvector, as the build plan
states.

## Evidence and people

A finding, a figure or a condition carries its evidence (`document` with line IDs, `calculation`,
`rule`, `checklist`, `passage`). Corrections, overrides and condition decisions keep the original
beside the change, with who, when and why, and write an audit event. A sign-off records that a
person reviewed a report version; it is never a decision.

## Verified

- Golden tests: every worked example of the Feature Design to the cent (`backend/tests/golden`).
- Endpoint matrix: every endpoint against 401, 403, other-pillar 404 and 422 (`tests/db/test_endpoint_matrix.py`).
- Both demo stories through the HTTP API, upload to sign-off (`tests/db/test_demo_stories.py`).
- Provider evaluation, Claude API and Bedrock, 6/6 checks each (`docs/provider-evaluation.md`).
- Guideline evaluation, keyword search: 16 questions, retrieval 14/14, no-support 2/2
  (`python -m app.rag.evaluate`). Hybrid search is not yet evaluated on a reviewed set.

## Not built (Phase 2)

Multi-tenant row-level security, AWS deployment (ECS, SQS, Cognito), the publishers' real guide
text, Feature 9 (case summary and letters), credit annotations
(`PATCH .../credit-analysis/latest/items/{item}`), an `llm_calls` table (the gateway logs only), and
a rules-only report so the recommendation can be signed off before the agents run.
