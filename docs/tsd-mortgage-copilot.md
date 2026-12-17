# Mortgage copilot: Technical Specification (TSD)

**Covers:** Mortgage onboarding · Mortgage underwriting · Mortgage loss mitigation
**Describes:** the code as built, 9 December 2026. The agents folder, the Neo4j copies and monitoring were updated to 16 December 2026 (branch `feat/abhay/ai-monitoring`).
**Functional behaviour:** [fsd-mortgage-copilot.md](fsd-mortgage-copilot.md)
**Related:** [architecture.md](architecture.md) · [database-schema.md](database-schema.md) · [state-machines.md](state-machines.md) · [underwriting-agent-architecture.md](underwriting-agent-architecture.md) · [loss-mitigation-agent-architecture.md](loss-mitigation-agent-architecture.md) · [rag-pipeline.md](rag-pipeline.md) · [tsd-personal-banking-copilot.md](tsd-personal-banking-copilot.md)

## How to read this document

Sections 1 to 4 are the foundation every part shares. Sections 5 to 7 describe one part each (onboarding,
underwriting, loss mitigation). Sections 8 to 13 cover the data, the API, the AI, security, testing and running it.
A short rule runs through everything: **code decides and calculates; the model reads, labels and writes; a person
decides.** Where this document says "the model", it means a call through `app.llm.gateway`, or for an agent a chat model from `app.llm.models.get_model`.

## 1. Architecture

```
Next.js (frontend/)  ── /api/proxy adds the sign-in token ──►  FastAPI  /api/v1  (backend/app/api)
 /apply                (borrower portal)                          │
 /underwriting/...     (mortgage staff)                           ├── services/   rules, calculations, reviews (pure code)
 /loss-mitigation/...  (mortgage staff)                           ├── agents/     LangGraph graphs, tools, guardrails
 /files/{case}         (case page)                                ├── llm/        the only code that talks to a model
                                                                  ├── rag/        guideline search
                                                                  │
            Postgres + pgvector ◄─────────────────────────────────┤  tenant row-level security, audit_events
            Redis ◄── arq queue ──► worker (app/worker.py) ───────┤  document pipeline, analyses, agents, drafts
            S3 (originals, page images) ◄─────────────────────────┤
            Neo4j (optional) ◄────────────────────────────────────┘  derived copies: guideline links, case trail
                                         llm.gateway ──► Claude API · Claude on Bedrock · Gemini · OpenAI
```

| Layer | Contents |
|---|---|
| Context | The case, its documents and lines, stored analyses, the dossier, the guideline library, the loan record, the investor's rule set |
| Deterministic | Ingestion checks, validation, completeness, income, assets, credit, budget, the rules engine, the lender view, the compliance clock, every text check |
| Agents | Supervisor, researchers, what-if analyst, writer, critic, drafter, chat. All read-only; all outputs checked by code |
| Human review | Confirming document values, confirming the hardship items, overriding a condition, deciding conditions, signing off, second review, recording an outcome, reviewing a draft |
| Monitoring | `audit_events`, `agent_runs`, `agent_tool_calls`, `analysis_runs`, `case_stage_records`, job rows, optional LangSmith traces with check scores (10.3) |

| Fixed rule | How it is enforced |
|---|---|
| Money is never a float | `Decimal` in code, `NUMERIC` in Postgres, strings in YAML and JSON. A figure is `{value, working}` |
| The AI never calculates | Calculations live in `services/` and return a `Calc` or `Check` with working and evidence |
| Only `app/llm` imports a provider SDK | `backend/tests/llm/test_provider_isolation.py` (also limits `langgraph` to `app/agents`) |
| The frontend never calls a model | It talks only to `/api/v1` through the proxy |
| Settings are versioned and labelled | Every file in `backend/config` carries `version` and `label` |

## 2. Code map

### 2.1 Backend (`backend/app`)

| Path | Purpose |
|---|---|
| `main.py`, `settings.py`, `storage.py`, `worker.py` | App start-up, environment settings, S3 access, the arq worker |
| `api/routers/` | HTTP routes: `borrower`, `cases`, `documents`, `completeness`, `income`, `asset_liability`, `credit_analysis`, `underwriting`, `guidelines`, `hardship`, `intake`, `lm_pipeline`, `lm_recommendation`, `drafts`, `compliance_clock`, `lending`, `chat`, `audit`, `jobs`, `auth` |
| `api/deps.py`, `api/errors.py`, `api/schemas/` | Sign-in and permission checks, error shape, request and response models |
| `services/ingestion.py`, `pipeline.py`, `classification.py`, `extractor.py`, `validation.py`, `ocr.py`, `doc_lines.py`, `normalize.py`, `fake_reader.py` | The document pipeline |
| `services/completeness*.py`, `income*.py`, `assets.py`, `asset_runs.py`, `loan_scenarios.py`, `transaction_labels.py`, `credit*.py`, `calculations.py`, `flags.py` | Underwriting analyses |
| `services/hardship*.py`, `budget*.py`, `rules_engine.py`, `rules_config.py`, `recommendation_runs.py`, `waterfall_status.py`, `lender_views.py` | Loss mitigation analyses and rules |
| `services/case_pipeline.py`, `case_stages.py`, `case_events.py`, `timing*.py`, `second_review.py`, `drafts.py`, `draft_templates.py`, `draft_checks.py` | The loss mitigation pipeline, dates, second review, communications |
| `services/portal.py`, `intake_checks.py`, `case_status.py`, `loan_match.py`, `lending_views.py` | Borrower side, status moves, loan match, staff and borrower views, dashboard |
| `services/reports.py`, `report_writer.py`, `review_conditions.py`, `review.py` | Reports, findings, conditions, sign-off |
| `services/guidelines.py`, `rag/` | Guideline library, retrieval, answer checks |
| `services/graph/` | The derived Neo4j copies: guideline links and the case trail (section 3.7). The only code that imports the Neo4j driver |
| `evaluation/` | Evaluations run by hand or by CI: personal loan agent experiment, AI quality judge, policy search comparison |
| `services/audit.py`, `security.py`, `auth_config.py`, `queue.py`, `config_versions.py` | Audit, tokens, permission map, job queue, config version records |
| `agents/underwriting/` (`run.py`, `graph.py`, `supervisor.py`, `subagent.py`, `guideline_researcher.py`, `whatif_analyst.py`, `critic.py`, `case.py`), `agents/prerequisites.py` | The underwriting agent graph and its agents |
| `agents/loss_mitigation/` (`run.py`, `graph.py`, `pipeline.py`, `supervisor.py`, `subagent.py`, `guide_researcher.py`, `regulation_researcher.py`, `whatif_analyst.py`, `critic.py`, `state.py`, `case.py`, `checks.py`, `final_wording.py`), `agents/communications.py`, `agents/jobs.py` | The loss mitigation case graph, report graph and drafter |
| `agents/common/` (`state.py`, `nodes.py`, `invoke.py`, `logged.py`, `runner.py`, `writer.py`, `draft.py`, `dossier.py`, `findings.py`, `research.py`, `guardrails.py`, `context.py`, `skills.py`, `classic.py`) | What the pillars share: the graph's state and tail, building and running an agent, the code checks |
| `agents/scores.py` | The four numbers the code checks report on each traced unit of work |
| `agents/tools/` | The agents' `@tool` functions (`guidelines`, `what_if`, `evidence`, `lm`), their `ToolContext` and `ToolOutput` |
| `agents/middleware.py`, `checkpoint.py`, `config.py`, `chat.py` | The one middleware file (call log, tokens, safe errors, limits, tool audit), graph checkpoints, agent settings, staff chat |
| `llm/gateway.py`, `models.py`, `tasks.py`, `checks.py`, `adapters/`, `config.py`, `tracing.py`, `embeddings.py` | The model gateway (non-agent calls), `get_model` (agents) and text checks |
| `prompts/*.md`, `prompts/skills/`, `prompts/schemas/` | Versioned prompts, procedure notes, output shapes |
| `db/models/`, `db/migrations/`, `db/enums.py`, `db/tenant.py`, `db/seed.py`, `db/reset_demo.py`, `db/demo/` | Tables, migrations, enums, row security, demo data |

### 2.2 Frontend (`frontend/src`)

| Path | Purpose |
|---|---|
| `app/apply/` | Borrower portal (`/apply`, `/apply/register`, `/apply/{case}`) |
| `app/(staff)/` | Staff home (combined dashboard and chat), `/files/{case}` (case page and document review), Personal Banking pages |
| `app/[pillar]/...` | The mortgage screens: dashboard, cases, document intelligence, income analysis, assets and liabilities, guideline assistant, underwriting copilot, pipeline, document intake, hardship and budget, recommendation, communications, HITL actions, context settings |
| `components/<feature>/` | One folder per feature (`documents`, `income`, `assets`, `copilot`, `guidelines`, `hardship`, `pipeline`, `recommendation`, `communications`, `compliance`, `portal`, `lending`, `settings`, `hitl`) with tests beside the code |
| `lib/*.ts`, `lib/*-real.ts`, `lib/*-types.ts` | Typed API client, sample data (used only when `NEXT_PUBLIC_USE_MOCKS=true`), `api-types.ts` generated from the contract |
| `lib/nav.ts` | The menu for each pillar and which items are `live` or `soon` |

Pillar URL segments: `underwriting` (loan processing) and `loss-mitigation`.

## 3. Shared platform

### 3.1 Sign-in, roles and permissions

- `POST /api/v1/auth/login` returns a signed token (HS256, `JWT_SECRET`; production refuses a weak secret or the demo
  password). Token life is `access_token_minutes` (480) from `config/auth.yaml`.
- `api/deps.py::get_current_user` decodes the token and then **reads the user from the database on every request**
  (`users.is_active` must be true). A switched-off account gets 401; the database role, not the token's, decides.
- Routes depend on `require_permission(...)`. The map is `config/auth.yaml` (version `2026-12-09.1`, `illustrative`):

| Permission | Roles |
|---|---|
| `staff.access` | admin, underwriter, loss_mitigation |
| `underwriting.review` | admin, underwriter |
| `loss_mitigation.act` | admin, loss_mitigation |
| `borrower.apply` | borrower |
| `policy.view`, `policy.edit`, `policy.review` | admin |

- Borrower routes (`/api/v1/borrower/*`) and staff routes are separate routers. Every staff router has a staff guard and
  a pillar check (a case of the other pillar answers 404). Malformed case IDs answer 404, like unknown ones.
- `require_open_file` returns 409 `file_locked` when the case is `Outcome recorded` or `Withdrawn`.
  `require_may_change` adds 409 `second_review_in_progress` for anyone but the first reviewer.

### 3.2 Tenants and row-level security

Migration `0032` puts forced row-level security on the 22 tenant tables (cases, parties, loans and the case-scoped
tables). `app/db/tenant.py` sets `app.tenant_id` at the start of every transaction from the token's `tid` claim, with
`set_config(..., true)`, so a pooled connection never carries one request's tenant into the next. Jobs, the seed and
tests run unscoped. RLS protects only when the database role is neither a superuser nor `BYPASSRLS`; the API logs at
start-up whether it is.

### 3.3 Jobs and the worker

| Item | Detail |
|---|---|
| Queue | Redis with arq. `app/worker.py` registers: `process_documents`, `run_income_analysis`, `run_asset_analysis`, `run_credit_analysis`, `run_hardship_reading`, `run_recommendation_rules`, `run_agents`, `run_lm_pipeline`, `run_lm_draft`, `run_policy_lab` |
| Limits | `worker_job_timeout` 1,800 s; `worker_max_jobs` 4 |
| Status | A `jobs` row (`queued → running → succeeded or failed`, with `progress`, `error`). The browser polls `GET /api/v1/jobs/{id}` |
| One run at a time | Starting a report while the case's agents job is active answers with that job. A job silent for `jobs.active_window_seconds` (600) counts as lost. `ensure_inputs` also takes a Postgres advisory lock for the case |
| Queue down | The request answers 503 `queue_unavailable` |

### 3.4 Storage

Originals and page images live in S3 only (there is no local fallback):
`{S3_PREFIX}cases/{case_id}/documents/{document_id}/original` and `.../pages/{n}.png`. Postgres holds the key
(`documents.s3_key`, unique), the SHA-256, MIME type, size and page count. The page image route returns a 5-minute link
after checking that the caller sees the case and that the document belongs to it. Original files are never sent back.

### 3.5 Configuration (all in `backend/config`)

Every file carries `version` and `label`; a run records the versions it used in `analysis_runs.config_versions` (and
`config_versions` rows).

| File | Holds |
|---|---|
| `auth.yaml` | Permission map, token life |
| `portal.yaml` | Borrower wording, consent text, documents asked per product, income comparison level |
| `ingestion.yaml` | File size (25 MiB), render resolution, OCR settings, table-column settings |
| `document_fields.yaml`, `validation.yaml` | Fields per document type; flag messages and certainty settings |
| `checklists.yaml` | Required-document checklists and gap messages |
| `income_method.yaml`, `thresholds.yaml` | Income method; every threshold and flag message for assets, budget, credit |
| `hardship.yaml` | Hardship categories |
| `rule_sets/sample_investor_a_v1.yaml` | The investor's options, conditions and lender view settings |
| `lm_pipeline.yaml` | Investor to rule set, checklist, wording patterns, Regulation X topics, second-review triggers |
| `timing_rules.yaml` | Compliance clock rules, lead time, holidays |
| `communications.yaml`, `templates/lm/` | Draft patterns and templates |
| `agents.yaml`, `skills.yaml` | Agent budgets, priorities, graph switches; skills per agent |
| `llm.yaml`, `rag.yaml` | Provider and model per task; retrieval settings |
| `evaluation.yaml` | The AI quality judge: agreement target and live sample rate |

### 3.6 Audit

`audit_events` is append-only (`tests/db/test_audit_append_only.py`): `at, actor_id, role, case_id, action, entity_type,
entity_id, before, after, reason`. Every correction, override, review, sign-off, outcome, upload and question writes one.
`GET /cases/{id}/audit` pages through them. The loss mitigation event log merges audit events, agent runs, tool calls and
analysis runs read-only.

### 3.7 Neo4j copies (derived, read-only)

Added 10 December 2026. Postgres and the files stay the source of truth, nothing depends on Neo4j, and only
`services/graph/` imports its driver. `make up` starts it (`neo4j:5-community`); it is used when `NEO4J_URI` is set.

| Copy | Holds | Used by | Rebuild |
|---|---|---|---|
| Guideline links | Passages, concepts and the links between them, from `data/sources` | Guideline retrieval (6.2); memory answers if Neo4j is off or slow | `python -m app.services.graph.rebuild --rulebook` |
| Case trail | What one case's results rest on: IDs, versions, timestamps and codes only, never a figure, name, document text or free text | The `services.graph.trace` command line: `why` (what a result rests on) and `impact` (which cases relied on a passage, rule set, prompt or policy pack) | `python -m app.services.graph.rebuild --case <ref>` or `--all-cases` |

Neither copy is rebuilt automatically. The case trail has no screen and no API route, and no tenant isolation of its
own. Design and limits: [case-trail-graph.md](case-trail-graph.md), [rag-pipeline.md](rag-pipeline.md). Tests:
`tests/graph/`, `tests/rag/test_graph_expansion.py`.

## 4. The document pipeline (shared by all three parts)

One arq job per upload takes each document through `ingest → classify → extract → validate → ready`
(`services/pipeline.py`). Each stage **replaces** its own output, so it can be run again or alone (a type change re-runs
`extract`, `validate`, `ready`).

| Stage | What happens |
|---|---|
| ingest | File checked (PDF, PNG or JPEG; 25 MiB). Each page is rendered at 200 dpi. Text comes from the PDF text layer; a page with fewer than 20 characters, or an image, goes to Tesseract OCR (deskew up to 10°, denoise, adaptive threshold). Lines get IDs (`p1-L31`) and bounding boxes as fractions of the page. Table rows are also kept with their columns, worked out from where each word sits (`layout_text`); only the value reading uses them |
| classify | A model names the type from the lines only, with a certainty. It is applied automatically only when certain; otherwise status `type_needed` and a person chooses. A chosen type that strongly disagrees with the prediction raises `DI-W502` |
| extract | A **new** `extraction_runs` row; the model returns each field with the lines it came from, in batches of at most 4 pages (`extraction.max_pages_per_call`). The model copies; it does not calculate |
| validate | Code normalises amounts and dates, finds each value in its cited text (`DI-W601`), runs the arithmetic checks `DI-CHK-01..08`, page checks (`DI-W701`) and sets a certainty per field. A cited OCR line below 0.80 confidence lowers certainty |
| ready | Status becomes `needs_review` (anything left for a person), `reviewed`, `type_needed` or `failed`; a template summary, borrower and period are set |

After `process_documents` finishes, `portal.documents_processed` runs: a borrower case moves from `Checking documents` to
`With our team`, a personal loan case reruns its checks, and a mortgage case with a borrower name runs completeness.

**Reader modes.** `PIPELINE_LLM=auto` uses the real model tasks; `fake` forces `services/fake_reader.py`, a rule-based
reader used offline and in tests (it records `provider: fake`). `OCR_ENGINE=tesseract|none`.

**Review.** `PATCH .../fields/{name}` confirms or corrects a value: `fields` keeps `original_value`, the new
`value`, `review_status` (`unreviewed → confirmed | corrected | rejected`), `reviewed_by` and `review_reason`. A person's
change rewrites the dependent analysis with no model call and writes an audit event. `PUT .../type` changes the type and
re-queues the later stages. An Admin may **set a document aside** (reason needed); a borrower may replace one. A set-aside
file stays viewable by staff and is skipped by every reader through one shared "documents in use" filter.

## 5. Part A: Mortgage onboarding (`services/portal.py`)

### 5.1 Components

| Piece | Where |
|---|---|
| Sign-up | `POST /borrower/register` (public router). Email unique, password ≥ 8 characters. No email verification in the demo |
| Application | `applications` (case, borrower, product, amount, term, purpose, currency) and `application_versions` (declared answers; never overwritten; a staff correction is a new version with a reason) |
| Case | A `cases` row `source=borrower`, `product=mortgage`, `market=US`, reference `LP-nnnn`, status `draft`, hidden from staff lists, dashboard and chat |
| Consents | `application_consents` (key, wording version, time) |
| Messages | `borrower_messages`: written and released by a person; the portal shows only released ones |
| Requests | `information_requests` (`open → closed | cancelled`) |
| Status history | `case_status_history` (who, when, why) written by `case_status.move` |

### 5.2 Routes (`/api/v1/borrower`)

| Method and path | Purpose |
|---|---|
| `POST /register` | Create a borrower login |
| `GET /options` | Products offered, their forms, documents and consent wording |
| `GET, POST /applications` | List mine; start one (`kind`: `mortgage`, `personal_loan`, `hardship`) |
| `GET /applications/{id}` | Mine only: answers, documents with their messages, still needed, status, released messages |
| `PUT /applications/{id}/answers` | Save answers (a new `application_versions` row) |
| `POST /applications/{id}/consents` | Give a consent |
| `POST /applications/{id}/documents` | Upload (202; queues `process_documents`) |
| `PUT /applications/{id}/documents/{doc}/type` | The borrower says what one of their own files is |
| `POST /applications/{id}/submit` | `{send_anyway}`; see 5.3 |
| `POST /applications/{id}/request-answered` | "I have sent it" |
| `POST /applications/{id}/withdraw` | Withdraw |
| `POST /applications/{id}/revised-terms` | Personal loan only |

### 5.3 Rules in code

- **One unfinished application of each kind** per borrower (hardship exempt): enforced in `portal.start`.
- **Required answers** (`REQUIRED["mortgage"]`): full name, date of birth, address, employer, employment start date,
  monthly gross income, property value; plus application `amount` and `purpose`; plus both consents.
- **`intake_checks.assess`** compares the borrower's files with what is asked. For a mortgage it adds
  `_mortgage_warnings`: where the mortgage checklist (`pillar1-wage-earner@1`) is only partly met, each gap is named. The
  borrower sees fixed sentences from `portal.yaml` (`reading, accepted, team_checks, unreadable, type_needed, not_needed,
  too_old, expired, not_enough`).
- **`submit`** refuses with 422 `incomplete` (missing items) or 422 `check_documents` (warnings, unless
  `send_anyway`; a send-anyway writes `application.sent_with_warnings`). It then sets the case's names, employment type
  and `reference_date = today`, syncs `case_participants`, moves `draft → submitted → (checking_documents | with_our_team)`
  and runs the checks for the product.
- **`withdraw`**: refused for hardship and for `draft`, `outcome_recorded` and `withdrawn`; cancels an open request;
  moves to `withdrawn`.
- **The borrower view** (`lending_views.borrower_view`) is built from an allow-list: status label, still-needed list,
  released messages, released letters. It never carries flags, scores, ratios, rule results or AI text.

### 5.4 Status machine

`services/case_status.py` holds `ALLOWED` (a dictionary of allowed moves). Every move goes through `move()`, which checks
the table, updates `cases.status`, and writes `case_status_history` and an audit event. Anything else raises
`StatusError`. See [state-machines.md](state-machines.md) section A for the full table, including the personal loan moves.

## 6. Part B: Mortgage underwriting

### 6.1 Analyses (plain code, `{value, working}`)

Each analysis is a pure module plus a `*_runs.py` module that gathers the case's documents, stores the run, and reads it
back; a router calls it; a worker function runs the slow part. Results are `analysis_runs` rows (feature `income`,
`assets`, `credit`, `completeness`) with `calculations` rows (`name, value NUMERIC(20,6), unit, formula, inputs,
working, evidence`). "Latest" means the newest run for the case and feature.

| Analysis | Modules | Tables | Notes |
|---|---|---|---|
| Completeness | `completeness.py`, `completeness_runs.py`; `checklists.yaml` | `completeness_results` (`items` jsonb with computed status and override beside it) | Rules: `coverage_days`, `coverage_months` (per account), `tax_years`, `recency`, `present` (`signed` also needs a signature date). Checklist `pillar1-wage-earner@1`. `PATCH .../completeness/latest/items/{id}` overrides an item with a reason |
| Income | `income.py`, `income_runs.py`, `calculations.py`; `income_method.yaml` | `income_components` (`included`, `exclusion_reason`, `original_included`, `review_reason`) | Components by earnings wording (base, overtime, bonus, commission). Base = rate × regular hours × periods ÷ 12; year-to-date average; pay frequency table (weekly 52, biweekly 26, semi-monthly 24, monthly 12) with period-length checks; variable income needs 24 months of history (`variable_history_check`); tolerance `max(1.00, 0.5% of larger)`; decline flag above 5%. Flags `INC-CHK-01..04`, `INC-W101..105`. Employer names are compared after dropping suffixes (`inc, llc, corp, ...`). Box 12 deferral codes (`D`) explain Box 5 minus Box 1 |
| Assets, liabilities, DTI | `assets.py`, `asset_runs.py`, `loan_scenarios.py`, `transaction_labels.py` | `loan_scenarios`, `transactions`, `obligations` | A model labels transactions (`label-transactions@1`, 14 categories); code does totals, large-deposit test (≥ 1,000.00), recurring debit (≥ 2 months, within 1.00), payroll match (1.00, 3 days), obligations from bank and report with `counts_toward_dti`, DTI review level 43%, rent excluded on a purchase. Flags `AL-W101..107`, `AL-I101`. A person's reclassification keeps `original_category`; an obligation include or exclude keeps `original_counts_toward_dti` |
| Credit | `credit.py`, `credit_runs.py`; `thresholds.yaml` | `credit_scores`, `tradelines`, `credit_inquiries` | Representative score (`middle_of_three_lower_of_two`), utilisation per account (30%), late lookback 24 months, inquiry window 120 days, match 30 days. Flags `CR-W101..105`, `CR-I101..102` |

A failed or missing input produces an `info` flag ("Cannot compute X: Y not found"), never a guess. An analysis is **stale**
when a document was added, read again or corrected, the loan scenario or a labelled line changed (assets), an
analysis it reads is newer, or its settings changed since it started (`agents/prerequisites.py`).

Provenance columns (`source_system`, `source_table`, `source_record_key`, `verified_at/by`, `confidence_score`,
`record_version`) sit on the eight source-derived tables (migration `0031`).

### 6.2 Guideline retrieval (Feature 5)

Sources are Markdown files in `data/sources/` (one passage per section, ID `<source>.<section>`) plus seeded Sample
Investor A passages, all labelled illustrative. Retrieval is configured by `config/rag.yaml`.

| Mode | How |
|---|---|
| Section | A section number named in the question |
| Keyword (BM25) | In code (`rag/store.py`); a passage must carry `min_coverage` of the question's term weight |
| Meaning | Cosine similarity of 1,024-value embeddings (Titan Text v2 on Bedrock), from `min_similarity` (0.27) |
| Hybrid (current setting) | Reciprocal rank fusion (`rag/hybrid.py`): named sections first; every keyword hit kept; meaning-only hits fill remaining places up to `top_k` |

Passage vectors are stored in `rag_chunks` (pgvector, migration `0034`) with a hash of the text and the model name, so only
a changed passage re-embeds; an advisory lock stops two processes doing it together. If meaning search cannot run the
result is exactly the keyword result and the record says `keyword_only` with one reason (`disabled`, `not_prepared`,
`preparing`, `service_error`, `timeout`, `model_mismatch`). Only the question is ever embedded, never a case fact.
Everything that answers a question calls `RagStore.retrieve()` (kept so by `tests/rag/test_search_callers.py`).

**Aliases and linked passages** (10 December 2026, switched by `alias_expand` and `graph_expand` in `rag.yaml`). Before
searching, an alias from `data/sources/concepts.yaml` is replaced by the phrase the guides use (plain string matching).
After ranking, passages that a hit `overrides`, `implements`, `refers_to` or `supersedes`, its parent, and the passages
of a matched concept are added, up to `expand_limit` (6) within `max_hops` (3), only from the source set asked and never
when search found nothing. The links come from Neo4j or, failing that, from memory (the retrieval record says which).
Both settings are illustrative and not tuned.

**Answer** (`POST /guidelines/ask`): retrieve → model (`answer@3`) writes short sentences with citations → code removes any
sentence whose citation, quote or figure fails. No passage → "no supporting passage found" and no model call. Feedback goes
to `POST /guidelines/answers/{id}/feedback`. The question, answer, removed sentences and retrieval record go to the audit
event `guideline.asked`.

### 6.3 The underwriting agent graph

`agents/underwriting/graph.py` (a LangGraph `StateGraph`). The agents are LangChain `create_agent` agents; their
models come from `app.llm.models.get_model(task)` (settings in `config/llm.yaml`), not from the gateway. A learner's
map of the folder is `backend/app/agents/README.md`.

```
worker: ensure_inputs (income → credit → assets if missing or stale)
graph:  START ──► research ──► write (Writer) ──► critic ──► redraft (once) ──► guardrails (code) ──► finalize (code)
        research = the Supervisor agent, whose tools are ask_guideline_researcher, ask_whatif_analyst and coverage,
                   then a merge in code; or the fixed questions when graph.agentic_underwriting is false;
                   a re-run of only the Writer or the Critic reuses the stored research
```

The Supervisor phase is one graph node, so one checkpoint: a failure part way reruns that phase. The steps from `write`
on are shared by every pillar (`agents/common/nodes.py`).

| Setting (`agents.yaml`, illustrative) | Value |
|---|---|
| `graph.agentic_underwriting` | `true` (false = fixed `research_questions`, no Supervisor or sub-agents) |
| `graph.research_rounds` | 2 (no longer read: one Supervisor run replaces the plan and the follow-up round) |
| `graph.max_research_tasks`, `research_concurrency` | 4, 3 (the task cap is enforced in the sub-agent tools; the concurrency applies to the default tasks) |
| `tools.max_steps` | 3 (4 for the what-if analyst) |
| `tools.max_calls_per_step`, `max_result_chars`, `max_passage_chars` | 2, 4,000, 1,500 |
| `context.max_block_chars`, `max_notes_chars`, `max_transcript_chars` | 12,000, 3,000, 6,000 |
| `inputs.auto_run`, `stale_after_input_change` | `true`, `true` |
| `jobs.active_window_seconds` | 600 |

- **Dossier** (`agents/common/dossier.py`): stored figures with working, open flags, unmet checklist items. **Findings**
  (`agents/common/findings.py`): one per flag or gap, each with a review priority from `priority_by_code` (first matching pattern
  wins). Priority is the order to review in, never eligibility.
- **Tools** (`agents/tools/`, each a `@tool`): `search_passages`, `get_passage` (guideline researcher), `what_if` (what-if
  analyst; all arithmetic is the service's), `lookup_evidence`, `check_wording` (critic). Each agent gets only its own tools.
  The Supervisor's tools are the sub-agents, wrapped as tools. A bad call returns an error the model can read, never an
  exception. A passage ID becomes citable only after a tool returned it in this run (`ToolContext.retrieved`); a figure a
  tool computed joins the allowed numbers (`computed_numbers`).
- **Middleware** (`agents/middleware.py`, one file, added to every agent by `agent_middleware`): `ModelCalls` writes the
  `app.llm.calls` log line, adds up tokens, turns a provider error into one that carries a class and status only, treats
  a reply cut off or refused as an error, ends a run cleanly when the step budget is spent and asks once more when the
  structured answer does not validate; `StepLimits` handles the `require_tool` reminder; `ToolCalls` enforces the
  per-turn cap, refuses a repeated call, never echoes arguments and writes each call to `agent_tool_calls` (arguments are
  IDs and parameters, never document text).
- **Checks** (`agents/common/research.py`, `common/guardrails.py`, `loss_mitigation/final_wording.py`): a reference survives only if a tool returned its
  passage in this run, its quotation is an exact piece of that passage and its figures are the passage's own; a what-if
  scenario only if its figures are the tool's (numbered `what_if.<n>.<name>`) and it uses no other number. The critic's
  "pass" with code issues is treated as "fix". Removals go to `guardrail_results.research`, with the plan, gaps and failed
  tasks.
- **Failure handling.** A failed sub-agent leaves only its part out; if all fail the research reads "not available" and the
  report still completes. Each agent's output is in `agent_runs`, so one agent can be re-run alone and writes the next
  report version on the same run.
- **Checkpoints** (`agent_checkpoints`, `agent_checkpoint_writes`, behind tenant security; `agents/checkpoint.py`): the
  graph's state after each step, thread = the analysis run. `resume=True` carries on without asking the model again for work
  already done. The state holds plain data only; the database session and the retrieval store travel in a context.
- **Output:** `report_writer.write_report` writes `reports` (kind `underwriting`, `source=agents`), `findings` and
  `review_conditions`. `reports.version` starts at 1 per run.

### 6.4 Review, sign-off and outcome

| Piece | Detail |
|---|---|
| Conditions | `review_conditions`: `text` (never changed), `decision` (`pending, accepted, edited, rejected`), `edited_text` (required when edited), `reason` (required when edited or rejected), `decided_by/at`. A user-added condition has `source=user` |
| Routes | `PATCH .../underwriting-report/latest/conditions/{id}`, `POST .../conditions`, `POST .../sign-off`, `POST .../agents/{agent}/rerun` |
| Sign-off | `sign_offs` row (`report_version`, `signed_by`, `role`, `note`, `stage`, `outcome`). The response carries `pending_conditions` |
| Outcome | `POST /lending/cases/{id}/outcome` → `pl_underwriting.record_outcome`. Writes `application_outcomes` (append-only). `outcome_blockers` for any product: status `with_our_team` or `open`; a signed-off report that `memo_is_current`; a referred file needs a different person. The extra checks for `Proceed` (no prohibited rule, notes, conditions met) apply to personal loans only |
| Lock and reopen | `Proceed` or `Do not proceed` moves to `outcome_recorded`; `POST .../reopen` needs a reason and returns to `open` (staff case) or `with_our_team` (borrower case). The old outcome row stays |

`pl_underwriting.check_wording` refuses decision language in reasons and reopen notes.

## 7. Part C: Mortgage loss mitigation

### 7.1 How a case reaches the pipeline

| Source | Mechanism |
|---|---|
| Demo | `db/demo` seeds a case and a `loan_records` row (`source=synthetic`) |
| Borrower request | `borrower` router with `kind=hardship`; `portal.record_hardship_received` stamps the received date at the first upload (`case_events` kind `application_received`); `_match_quietly` stores a `loan_match_requests` row against `servicing_accounts` (a synthetic servicer register) and tells the borrower nothing |
| Staff confirmation | `POST /lending/cases/{id}/loan-match/confirm` → `loan_match.confirm`: refuses if already linked, if no match (422 `no_match`), or if the loan already has an open case (`already_open`); seeds the loan record from the account; the caller then starts the pipeline |
| SAP replica | Schema `sap` (30 tables, written only by `services/sap_sync`); the common layer (`parties`, `loans`, `loan_source_links`, ...) ties SAP and copilot records together. A replica-built loan record has no investor |

### 7.2 The case graph and stages (`agents/loss_mitigation/pipeline.py`, `services/case_pipeline.py`)

```
intake ─► documents ─► hardship_reading ─► budget ─► confirmation ──(all four confirmed)──► rules ─► report_graph
                                                         │ interrupt: the pass waits for a person
                                                         └── an earlier stage out of date ──► back to intake
```

| Stage | Module | Output |
|---|---|---|
| intake | `case_pipeline._intake` | Loan record found; `lm_pipeline.rule_sets[investor]` picks the file. No entry = `blocked` |
| documents | `completeness_runs` with `pillar2-hardship@1` | Checklist result; blocked if nothing is readable or no hardship letter |
| hardship_reading | `hardship.py`, task `hardship`, prompt `hardship@1` | `hardship_profiles` (reason, onset, duration, intent, timeline, each with quote, line refs, `verified`) |
| budget | `budget.py`, `budget_runs.py`; a model labels new lines | `budget_lines` (stated, observed, adjusted) and measures |
| confirmation | `case_pipeline._confirmation` | `waiting` until all four items are confirmed (`all_confirmed`) |
| rules | `rules_engine.py`, `recommendation_runs.py` | `waterfall_results`, `lender_views` (+ `lender_view_calculations`) |
| research, report | `agents/loss_mitigation/run.py`, `case.py` | `reports` kind `lm_recommendation`, `findings`, `agent_runs` |

**Records and out-of-date.** Each stage appends a `case_stage_records` row (`stage, outcome, input_fingerprint,
output_run_id, detail`; rows are only added; the highest `seq` of a stage is current). The fingerprint is a SHA-256 over
the IDs, versions, statuses and figures the stage reads (`case_stages.py`), never document text; it is taken **before**
the stage reads its inputs. *Out of date* is computed by comparing the stored fingerprint with the one the inputs give now,
never stored. `RESTS_ON` makes a stage out of date while an earlier stage it rests on is not current (rules are not
current behind an unfinished confirmation). A person's condition override is an input of the research, not of the rules.
After a change, `refresh_code_stages` recalculates the code-only stages (completeness, budget, rules, lender view,
compliance clock) at once, with no model call.

The graph never calls a model itself and holds IDs, outcomes and reasons only. Its state is checkpointed like the
underwriting graph (a stage that is current is skipped on restart).

### 7.3 The rules engine (`rules_engine.py`, `rules_config.py`)

- The rule set is a YAML file. Each condition has an `id`, a `kind` the engine implements, an optional `setting`, a
  `label`, an `expression` (shown as text) and a `passage_id`. Condition kinds in use: `hardship_resolved`,
  `duration_is`, `intent_is`, `surplus_at_least`, `surplus_at_least_arrears_share`, `months_delinquent_at_most`,
  `target_payment_below_contractual`, `no_earlier_option_met`, `none_defined`.
- Options run in file order; the engine stops at the first option whose conditions are all met; later options are
  `not_reached`. Status per condition and option: `met, not_met, not_evaluable, not_reached, needs_confirmation`. An
  earlier undecided option (needs confirmation or not evaluable) makes "no earlier option met" wait instead of reading met.
- Duration and intent are inputs only when a person has confirmed them. "Hardship resolved" is `not_met` unless a person
  confirms `resolved`. Surplus basis is **stated** (`settings.surplus_basis`).
- **Override:** `PUT .../conditions/{id}/override` (reason required) writes `overridden`, `override_reason`,
  `overridden_by/at` on `waterfall_results`; `original_status` keeps what the rules alone found. `waterfall_status.effective_status`
  gives the status after overrides.
- **Lender view:** pure `Decimal` code (`lender_views.py`): claim = unpaid balance + arrears; net recovery = property value ×
  (1 − discount) − costs; loss = claim − recovery; payment reduction × months; re-default share × loss; cost =
  reduction + re-default loss; difference = loss − cost. Each figure is a stored `calculations` row; the view lists their IDs.

### 7.4 The report graph (`agents/loss_mitigation/graph.py`, `supervisor.py`, `case.py`)

```
research: Supervisor ─► ask_guide_researcher ┐
  (an agent whose    ─► ask_regulation_researcher ├─► coverage (code) ─► merge (code)
   tools are these)  ─► ask_whatif_analyst   ┘
then: Writer ─► Critic ─► redraft (once) ─► guardrails ─► finalize
```

| Agent | Task name | Prompt | Tools | Skill chosen by code from |
|---|---|---|---|---|
| Supervisor | `supervisor` | `lm-supervisor@2` | `ask_guide_researcher`, `ask_regulation_researcher`, `ask_whatif_analyst`, `coverage` | — |
| Investor guide researcher | `guideline_researcher` | `lm-guide-researcher@4` | `search_passages`, `get_passage`, `get_waterfall_option` | the options in its task |
| Regulation X researcher | `regulation_researcher` | `regulation-researcher@2` | `search_passages`, `get_passage`, `get_case_facts` | the checklist outcome |
| What-if analyst | `whatif_analyst` | `lm-whatif-analyst@5` | `rules_what_if`, `get_waterfall_option` | the kind of change asked |
| Writer | `lm_writer` | `lm-writer@5` | none | — |
| Critic | `critic` | `lm-critic@2` | `lookup_evidence`, `check_wording`, `get_hardship_profile`, `check_option_claims` | — |
| Drafter | `communications_drafter` | `comms-drafter@1` | none | the draft type |

- Items: one per option the rules reached and one per `regulation_topics` entry that applies (`always`, `incomplete`,
  `delinquent`). A sub-agent tool refuses a task for an unknown item, a repeat, or one over `max_lm_research_tasks` (10); if no sub-agent produced a checked result, code runs a default plan. A
  Supervisor question with decision wording, or suggesting a recorded value change, is replaced by the standard question.
- `rules_what_if` runs the investor's rules with something changed, stores nothing, and labels every figure hypothetical. A
  what-if analyst that stops without calling it is reminded once. A scenario is kept only if it cites a result that tool
  returned.
- **Skills** (`prompts/skills/*.md`, mapped in `skills.yaml`) are procedure text only: no figure, period or rule. Their
  names and versions are recorded on each `agent_runs` row.
- **Wording guards** (`loss_mitigation/checks.py`, `final_wording.py`, patterns in `lm_pipeline.yaml`): see FSD 8.8. Just before
  saving, every text field is read again and sentences with decision wording or breaking the three wording rules
  (met claims, not-reached claims, "documented" expenses) are removed. "Facts to check" loses repeats.
- **Code writes each option's name and status**, in the investor's order and never ranked.

### 7.5 Review, second review, annotations

`sign_offs` (`stage` first or second, `outcome` reviewed or returned, `basis_fingerprint`, `second_reasons`).
`second_review.py` computes the state (`not_reviewed, reviewed, awaiting_second, returned`) from records and never stores
it. A record counts only for the report version and effective waterfall it names, and only while that report is current;
others stay visible as earlier. Triggers from `lm_pipeline.yaml`: `overridden_condition`, `no_home_keeping_option_met`.
While a second review is outstanding, only the first reviewer may act (`require_may_change`). `report_annotations` hold
notes beside a section; report text is never edited.

Error codes on these routes: 409 `out_of_date`, `on_hold`, `second_review_in_progress`, `second_review_outstanding`,
`not_reviewed`, `failed_checks`, `no_report`.

### 7.6 Compliance clock (`timing.py`, `timing_runs.py`, `case_events.py`)

- `case_events`: dates a person recorded (kinds `application_received, application_complete, earliest_unpaid_due_date,
  foreclosure_sale_date, first_foreclosure_filing`). A correction is a new row with `supersedes_id` and a required
  reason; each row is corrected once.
- `timing_items`: the date worked out from a rule in `timing_rules.yaml` and an event (`due_date`, `working`,
  `passage_id`, or `not_computed_reason` when no date). The newest row of a rule is current. Counting is
  `excluding_weekends_and_holidays` or `calendar_days`; holidays outside the listed years are not computed.
  `sale_distance` adds a check against a recorded sale date.
- `timing_actions`: `dealt_with` or `hold_override` (reason required) by a person. Holds (`step` `release` or `sign_off`,
  optionally for a `draft_type`) answer 409 `on_hold` until one of those exists.

### 7.7 Communications (`drafts.py`, `draft_templates.py`, `draft_checks.py`)

`drafts` (one per case and type), `draft_versions` (every generation, edit and regeneration; rows only added;
`sections`, `facts`, `input_fingerprint`, `check_results`), `draft_actions` (`reviewed`, `released`). Section kinds: `fixed`,
`list`, `facts`, `free`. Only `free` sections go to the model. Checks flag decision words, promises, unmatched figures and
dates, and for borrower drafts internal fields, option names and what-ifs; a failing section is regenerated once.
Release needs a reviewed version with no failed checks and no hold. A release covers one version of text and facts.
Released letters appear in the borrower portal (a person copies the text; nothing is emailed or posted).

## 8. Database

The tables are listed with columns in [database-schema.md](database-schema.md). By part:

| Part | Tables |
|---|---|
| Shared | `users`, `tenants`, `cases`, `documents`, `pages`, `lines`, `extraction_runs`, `fields`, `flags`, `jobs`, `audit_events`, `config_versions`, `analysis_runs`, `analysis_run_config_versions`, `calculations`, `reports`, `findings`, `review_conditions`, `sign_offs`, `agent_runs`, `agent_tool_calls`, `agent_checkpoints`, `agent_checkpoint_writes`, `rag_chunks`, `chat_conversations`, `chat_messages`, `chat_tool_calls` |
| Onboarding | `applications`, `application_versions`, `application_consents`, `information_requests`, `borrower_messages`, `case_status_history`, `case_participants`, `parties`, `party_identifiers`, `party_addresses` |
| Underwriting | `completeness_results`, `loan_scenarios`, `income_components`, `transactions`, `obligations`, `credit_scores`, `tradelines`, `credit_inquiries`, `application_outcomes`, `file_notes` (personal loan) |
| Loss mitigation | `loan_records`, `servicing_accounts`, `loan_match_requests`, `hardship_profiles`, `budget_lines`, `waterfall_results`, `lender_views`, `lender_view_calculations`, `case_stage_records`, `case_events`, `timing_items`, `timing_actions`, `report_annotations`, `drafts`, `draft_versions`, `draft_actions`, `loans`, `loan_parties`, `loan_source_links`, `loan_financial_snapshots`, `case_loans` |
| Integration | The 30 `sap.*` tables, `document_source_links`, `integration_events`, `reconciliation_results` |

**Conventions** (enforced by tests such as `test_currency_codes`, `test_status_columns`, `test_foreign_key_indexes`):

- UUID primary keys; `created_at` everywhere; `created_by` or `updated_by` on rows people change.
- Money `NUMERIC(14,2)`, ratios `NUMERIC(9,6)`, `calculations.value` `NUMERIC(20,6)` with a `unit`. Every money table has a
  three-letter `currency_code`.
- A status, type or kind column is a `VARCHAR` with a `CHECK` or a listed open vocabulary.
- Nothing is overwritten: corrections keep `original_*` and write an audit event.
- Files are in S3; tables store only the key. Case tables carry `tenant_id`, filled from the case by a trigger.
- A case's status lives only in `cases.status`.

Migrations run in order (`0001` to `0045`); each schema change is its own small change merged first (`alembic upgrade head`).

## 9. API

Base path `/api/v1`. The contract is `contracts/openapi.yaml`; `tests/api/test_contract_covers_served.py` keeps every
served path in it. Linted with `npx @redocly/cli lint contracts/openapi.yaml`.

| Group | Routes |
|---|---|
| Auth | `POST /auth/login` |
| Cases and documents | `POST, GET /cases`, `GET /cases/{id}`, `PUT /cases/{id}/profile`, `GET /cases/{id}/overview`, `POST, GET /cases/{id}/documents`, `GET .../documents/{doc}/extraction`, `GET .../documents/{doc}/pages/{n}`, `PATCH .../fields/{name}`, `PUT .../documents/{doc}/type` |
| Checklist | `POST /cases/{id}/completeness`, `GET .../completeness/latest`, `PATCH .../completeness/latest/items/{item}` |
| Income | `POST /cases/{id}/income-analysis`, `GET .../latest`, `PATCH .../latest/components/{id}` |
| Assets | `PUT, GET /cases/{id}/loan-scenario`, `POST /cases/{id}/asset-liability`, `GET .../latest`, `PATCH .../latest/obligations/{id}`, `PATCH .../latest/transactions/{id}` |
| Credit | `POST /cases/{id}/credit-analysis`, `GET .../latest` |
| Guidelines | `GET /guidelines/sources`, `GET /guidelines/passages/{id}`, `POST /guidelines/ask`, `POST /guidelines/answers/{id}/feedback` |
| Underwriting report | `POST /cases/{id}/underwriting-report`, `GET .../latest`, `POST .../latest/agents/{agent}/rerun`, `POST .../latest/conditions`, `PATCH .../latest/conditions/{id}`, `POST .../latest/sign-off` |
| Hardship | `POST /cases/{id}/hardship-assessment`, `GET .../latest`, `PUT .../latest/confirmations`, `PATCH .../latest/budget/{line}` |
| Pipeline | `POST, GET /cases/{id}/lm-pipeline`, `GET .../lm-pipeline/events`, `GET /cases/{id}/intake`, `POST /cases/{id}/events` |
| Recommendation | `POST /cases/{id}/lm-recommendation`, `GET .../latest`, `POST .../latest/agents/{agent}/rerun`, `PUT .../latest/conditions/{id}/override`, `POST .../latest/sign-off`, `POST .../latest/return`, `POST .../latest/annotations` |
| Drafts | `POST, GET /cases/{id}/drafts`, `GET .../drafts/{id}`, `PATCH .../sections/{id}`, `POST .../sections/{id}/regenerate`, `POST .../review`, `POST .../release` |
| Clock | `GET /cases/{id}/compliance-clock`, `POST .../items/{id}/dealt-with`, `POST .../items/{id}/hold-override` |
| Staff lending | `GET /lending/dashboard`, `GET /lending/cases`, `GET /lending/cases/{id}`, `POST .../outcome`, `POST .../reopen`, `POST .../documents/{doc}/set-aside`, `POST .../loan-match/confirm`, `POST .../information-request`, `POST .../information-request/cancel`, `POST .../messages` |
| Chat | `POST /chat/messages`, `GET /chat/conversations`, `GET /chat/conversations/{id}` |
| Other | `GET /jobs/{id}`, `GET /cases/{id}/audit`, the borrower routes in section 5.2 |

Error shape is `{code, message}`. The common codes: 401 (no or bad token, or account off), 403 (permission), 404 (unknown or
other-pillar case; never a hint about another borrower's data), 409 (`file_locked`, `out_of_date`, `on_hold`,
`second_review_*`, `already_linked`, `already_open`), 422 (validation, `incomplete`, `check_documents`, `no_match`), 503
(`queue_unavailable`).

## 10. AI design

### 10.1 What is an agent here

| Use | Shape | Tools |
|---|---|---|
| Classify, extract, label transactions, read the hardship letter, explain an income flag | One structured call each (`classify@2`, `extract@3`, `label-transactions@1`, `hardship@1`, `income-explain@1`) | None |
| Guideline answer | One structured call after retrieval (`answer@3`) | None |
| Underwriting copilot | Graph: Supervisor, two sub-agents with tools, Writer, Critic | Section 6.3 |
| Loss mitigation recommendation | Graph: Supervisor, three sub-agents with tools, Writer, Critic | Section 7.4 |
| Communications drafter | One call for the free sections | None |
| Staff chat | Tool loop (`portfolio-chat@2`): `list_cases`, `count_cases`, `case_summary`, `case_documents`, `loan_policy` | Read-only |

### 10.2 Gateway and tasks

`app.llm.gateway.run(task, prompt_id, variables, output_model)` is the one entry for every call that is not an agent; the
agents get a LangChain chat model from `app.llm.models.get_model(task)` with the same `llm.yaml` settings (Bedrock through
the Converse API). Provider and model per task are in
`config/llm.yaml` (version `2026-12-16.1`): default provider Bedrock (Claude Haiku 4.5 inference profile), with Claude API
(Opus 5.5), Gemini and OpenAI configured. Output is validated against a strict schema with **one retry carrying the
validation error**. Prompts live in
`prompts/<name>@<version>.md`; each says its inputs are data and `clean_text` stops any input closing the tag it sits in
(`tests/llm/test_prompt_injection.py`). Logs hold IDs, task names, token counts and tool names only.

| Task | Max tokens | Effort |
|---|---|---|
| `classify` | 2,048 | low |
| `extract` | 16,000 (default) | medium |
| `label_transactions` | 8,000 | low |
| `hardship` | 4,096 | medium |
| `income_explain` | 4,096 | low |
| `guideline_answer` | 4,096 | low |
| `underwriting_writer` | 8,000 | medium |
| `lm_writer` | 6,000 | medium |
| `critic`, `supervisor`, `guideline_researcher`, `regulation_researcher`, `communications_drafter`, `portfolio_chat` | 2,048 to 4,096 | low |
| `whatif_analyst` | 3,000 | low |
| `quality_judge` (Claude Sonnet 4.6; evaluation, see 10.4) | 2,048 | low |

Haiku 4.5 takes no effort setting; the adapter does not send it.

### 10.3 Tracing

`app/llm/tracing.py`: with `LANGSMITH_TRACING=true`, each gateway call is a named step (`llm.<task>`) and each provider call
a child run; traces go by agent (`LANGSMITH_AGENT_ID`). **Traces carry full prompts and answers**, so document text leaves
the machine. This is a deliberate exception to "logs hold IDs only", decided 6 December 2026, acceptable for synthetic
data. For real data set `LANGSMITH_HIDE_INPUTS=true` and `LANGSMITH_HIDE_OUTPUTS=true` or leave tracing off. Tests force it off.

**Work traces and scores** (16 December 2026). Each report, draft, staff chat answer and policy lab job is one trace tagged
`work` (`work_span`), with the model calls inside it. The code checks attach four numbers to it (`agents/scores.py`):
`checks_removed`, `decision_wording`, `unverified_figures`, `agent_failed`. Lower is better; only numbers and IDs are
added. A model step that fails is caught so the job finishes, so it shows in `agent_failed`, not as a LangSmith error.
A failure to send a score never reaches the job. Document classification and extraction, the hardship letter reader,
income explanations and the guideline assistant are traced but not scored.

### 10.4 Monitoring and evaluation

| Piece | State |
|---|---|
| Dashboard `Copilot quality` and four alerts | Set up by hand in LangSmith from [monitoring.md](monitoring.md); thresholds illustrative. Not held in the repository |
| AI quality judge | Grades personal loan memos only ([Personal Banking TSD](tsd-personal-banking-copilot.md) section 12). Not used on mortgage output |
| Evaluations in CI | `.github/workflows/ai-eval.yml`, section 12 |

## 11. Security and guardrails

| Control | How |
|---|---|
| Access | Permissions from `auth.yaml`; role read from the database each request; borrowers separate |
| Borrower isolation | `portal.owned` returns only the caller's application; the borrower view is an allow-list |
| Quiet loan match | The borrower is never told whether details matched; a person confirms |
| File lock | `require_open_file` on every write; a withdrawn or outcome-recorded case is locked |
| Second person | Second review by a different Admin; a referred file needs a different Admin |
| Prompt injection | Prompts state document text is data; inputs go through `clean_text`; outputs checked by code |
| Hardship letter | No letter text reaches an agent, only categories, confirmation state, months and line refs |
| Wording | `llm/checks.py` and `final_wording.py` remove decision wording; `extra_blocked_words` adds `guaranteed`, `you qualify`, `approval` |
| Tenants | Row-level security on the tenant tables |
| Audit | Every action writes `audit_events` (append-only) |
| Logs | IDs, task names, token counts, error classes only |
| Not hardened | No rate limit, lockout, token revocation, email check or file scanning on the portal; synthetic data only |

## 12. Evaluation and testing

On 16 December 2026 `uv run pytest` passed: 3,601 passed, 9 skipped, 43 live-provider tests not selected (they need
`-m live`). The golden tests (`tests/golden`) are part of that run. With `-m live`, 16 passed on Bedrock and 27 were
skipped for lack of other providers' keys.

| Area | Files (under `backend/tests`) |
|---|---|
| Worked examples to the cent | `golden/test_income_golden.py`, `test_assets_golden.py`, `test_credit_golden.py`, `test_budget_golden.py`, `test_rules_golden.py`, `test_reconciliation_golden.py`, `test_sap_loan_record_golden.py` |
| Documents | `db/test_pipeline.py`, `test_documents_api.py`, `test_ocr_scans.py`, `llm/test_extract.py`, `llm/test_classify.py`, `data/` (the generated documents and their defects) |
| Analyses | `db/test_income_api.py`, `test_asset_api.py`, `test_credit_api.py`, `test_completeness_api.py` |
| Agents | `agents/` (budgets, context, tools, middleware, research, guardrails, final wording, skills; the scripted chat model in `agents/fakes.py`), `db/test_agent_graph.py`, `test_agent_inputs.py`, `test_agent_research.py`, `test_agent_start.py`, `test_agent_checkpoint_saver.py`, `test_lm_agentic.py` |
| Loss mitigation | `db/test_case_pipeline.py`, `test_case_stages.py`, `test_lm_pipeline_api.py`, `test_second_review_api.py`, `test_compliance_clock_api.py`, `test_drafts_api.py`, `test_recommendation_api.py`, `test_hardship_portal.py` |
| Guidelines | `rag/`, `db/test_guideline_ask_api.py`, `test_rag_chunks.py` |
| Access and contract | `db/test_endpoint_matrix.py` (every endpoint against 401, 403, other-pillar 404 and 422), `api/test_contract_*`, `api/test_roles.py`, `db/test_row_level_security.py`, `db/test_account_access.py` |
| Stories | `db/test_demo_stories.py` (both stories over HTTP), `db/test_lending_journey.py` |
| Monitoring | `llm/test_tracing.py`, `agents/test_scores.py` |
| Graph copies | `graph/`, `rag/test_graph_expansion.py` |
| Isolation rules | `llm/test_provider_isolation.py`, `db/test_audit_append_only.py`, `db/test_status_columns.py`, `db/test_foreign_key_indexes.py`, `db/test_currency_codes.py` |
| Live providers | `-m live` (each provider skips without credentials): `agents/test_live_research.py`, `db/test_agent_research_live.py`, `db/test_lm_pipeline_live.py` |
| Frontend | `npm test` in `frontend/` (screens, banned-wording test, API client) |

Provider evaluation (6 checks each on Claude API and Bedrock) is in [provider-evaluation.md](provider-evaluation.md).
Guideline retrieval is evaluated with `python -m app.rag.evaluate` (16 fixed questions, plus a reworded set that has not
been reviewed by a person; hybrid search is therefore not yet shown to meet its stated conditions).

**In CI** (`.github/workflows/ai-eval.yml`): weekly and by hand, never on a pull request. It runs `pytest -m live`, loads
the demo cases on the runner (with a local S3 stand-in) and runs the personal loan agent experiment. It needs AWS and
LangSmith secrets and only appears once the file is on `main`; it has not yet run on GitHub.

## 13. Running and releasing

```bash
make up                        # docker compose up -d --build   (api :8000, worker, postgres, redis)
make migrate                   # alembic upgrade head
make data                      # generate synthetic documents
make reset-demo ARGS="--upload"                    # seed users and cases, read every document with the model
make reset-demo ARGS="--upload --fake-reader"      # no model provider needed
cd frontend && npm run dev     # http://localhost:3000, NEXT_PUBLIC_USE_MOCKS=false
```

- Demo logins: `admin`, `admin2` (password `DEMO_PASSWORD`, default `demo`); borrowers register at `/apply/register`.
- Check a provider first: `uv run python -m app.llm.smoke --provider all`.
- Backend checks: `uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest`.
- `PIPELINE_LLM=fake` turns the model off for documents; analyses and rules still run (they are code). `OCR_ENGINE=none` for
  machines without Tesseract.
- Changing a setting file means changing its `version`; golden tests that assert old values must be updated.
- A change to `contracts/` or a migration goes in its own small PR, merged first.

## 14. Technical limits and next steps

| Limit | Possible next step |
|---|---|
| The credit analysis has no screen | Build the screen from the existing API; add the annotation route |
| Wage earner checklist only | Add checklists and income methods for other employment types |
| Mortgage outcome has fewer blockers than the personal loan one | Add notes on flagged points and conditions marked met |
| Sign-off needs a report | Add a rules-only report kind so a recommendation can be signed before the agents run |
| SAP-built loan records have no investor | Add an investor source or a mapping table |
| `llm_calls` table never built; the gateway only logs | Build it, or keep logs and traces |
| Hybrid retrieval not yet shown to meet its conditions | A person reviews the reworded question set, then tune `min_similarity` |
| Portal not hardened for the public | Rate limit, lockout, email verification, token revocation, file scanning |
| Neo4j copies are rebuilt by hand, and the case trail has no screen | Rebuild after runs and sign-offs from the worker; add a screen |
| Extraction, hardship reading, income explanations and guideline answers are not scored | Score them from their own checks |
| Compliance clock covers three sample rules and two years of holidays | Compliance review, more rules, more years |
| The tracing service receives full prompts | Hide inputs and outputs, or stay off, for real data |
| Letters are copied out by hand | A delivery integration needs its own design and a compliance ruling |
