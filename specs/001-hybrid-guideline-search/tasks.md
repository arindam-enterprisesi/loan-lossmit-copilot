# Tasks: Hybrid Guideline Search

**Input**: Design documents in `specs/001-hybrid-guideline-search/`: [plan.md](plan.md),
[spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md),
[contracts/search-interface.md](contracts/search-interface.md), [quickstart.md](quickstart.md)

**Tests**: Included. Constitution VIII requires them; write each story's tests first and see them
fail.

**Format**: `[ID] [P?] [Story?] Description`. `[P]` means it can run in parallel with its
neighbours (different files, no unfinished dependency).

**Rules for every task**:

- Run backend commands from `backend/`.
- No test may call a real provider, except those marked `live`.
- Logs hold IDs, task names, counts and error class names only, never passage or question text.
- `backend/app/agents/tools/guidelines.py` and `backend/config/llm.yaml` already hold uncommitted
  edits made outside this feature. Keep them.
- Commit only when Abhay asks. The whole feature, migration 0034 included, ships in one PR (an
  exception recorded in plan.md under Complexity Tracking).

## Phase 1: Setup

- [X] T001 Add `pgvector` to `dependencies` in `backend/pyproject.toml` and run `uv sync`. If `uv run mypy app` later reports missing stubs, add `pgvector` and `pgvector.*` to the existing `[[tool.mypy.overrides]]` `ignore_missing_imports` list.
- [X] T002 [P] In `backend/config/llm.yaml`, keep the `embeddings` block (provider `bedrock`, model `amazon.titan-embed-text-v2:0`, dimensions `1024`) and bump `version` to `2026-12-02.1`. Run `uv run pytest tests/llm/test_embeddings.py tests/llm/test_prompts_and_config.py`.
- [X] T003 [P] In the local, git-ignored `backend/config/llm.local.yaml` (the file `LLM_CONFIG_PATH` in `.env` points to), set the same `embeddings` block as T002 and bump its `version`. Change nothing else in it.

## Phase 2: Foundational (blocks every user story)

### A. Storage (follows migration 0033)

- [X] T004 In `backend/tests/db/test_migration.py`, add `"rag_chunks"` to `D1_TABLES` under a comment `# Guideline search (migration 0034).`. Create `backend/tests/db/test_rag_chunks.py` asserting: inserting a row with a 1024-value vector and reading it back works; a second row with the same (`passage_id`, `part_no`) is rejected; `part_no` below 0 is rejected. See these fail.
- [X] T005 Create `backend/app/db/models/guidelines.py` with model `RagChunk` (table `rag_chunks`) and register it in `backend/app/db/models/__init__.py`. Columns: `id` uuid primary key via `uuid_pk()`; `passage_id` text not null; `part_no` integer not null, default 0, CHECK `>= 0` named `part_no_non_negative`; `source_id` text not null; `section` text not null; `heading` text not null; `text` text not null; `content_hash` `String(64)` not null; `embedding_model` text not null; `embedding` `pgvector.sqlalchemy.Vector(1024)` not null; `created_at` via `created_at_column()`; `updated_at` timestamptz not null, server default `now()`. Unique constraint on (`passage_id`, `part_no`). No `case_id`, no `tenant_id`, no foreign key, no vector index. Export the constant `EMBEDDING_DIMENSIONS = 1024`.
- [X] T006 Create `backend/app/db/migrations/versions/0034_rag_chunks.py` (`revision = "0034"`, `down_revision = "0033"`) creating `rag_chunks` exactly as in T005; downgrade drops it. The `vector` extension already exists (migration 0001). Run `uv run pytest tests/db/test_migration.py tests/db/test_rag_chunks.py` with Postgres up (`docker compose up -d postgres`).
- [X] T007 [P] Update `docs/database-schema.md`: the `rag_chunks` row in section 5 as built (columns of T005, no `tsv`, `page` or `paragraph_ref`); mark `guideline_sources` and `guideline_questions` as not built (sources are files, questions are in the audit log); add migration 0034 to "Migrations by day"; remove the "Embedding size" open question.

### B. Gateway embeddings

- [X] T008 [P] Create `backend/tests/llm/test_gateway_embed.py` using a fake embeddings factory (as in `tests/llm/test_embeddings.py`): `embed("embed_passages", texts, kind="documents")` returns one vector per text; `kind="query"` with other than exactly one text raises `ValueError`; a provider exception and a dimension mismatch raise `GatewayError`; two calls with the same `embeddings` settings build one embedder, and a call after the settings change builds a new one; the `app.llm.calls` log has task, provider, model, count, dimension, latency and success and no input text, on success and failure.
- [X] T009 Add `async def embed(self, task, texts, *, kind: Literal["documents", "query"]) -> EmbeddingResult` to `Gateway` in `backend/app/llm/gateway.py`. `Gateway.__init__` takes an optional `embedder_factory: Callable[[EmbeddingConfig], Embedder]`; the default calls `load_provider_env()` then returns `Embedder(config)`. The gateway keeps the embedder it built and builds a new one whenever `self.config.embeddings` differs from the settings it was built with. A missing `embeddings` section raises `GatewayError`. On failure log the error class name only, and raise `GatewayError` without the provider's message text. Existing `Gateway(adapters, config)` calls must keep working.

### C. Settings, fusion and the search interface

- [X] T010 [P] Create `backend/tests/rag/test_rag_settings.py`: `load_rag_config()` reads the new keys of T011, rejects `min_similarity` outside 0 to 1, `rrf_k` below 1, negative weights, non-positive times and an unknown `passage_text`; `label` is `illustrative`.
- [X] T011 In `backend/app/rag/config.py` and `backend/config/rag.yaml` add: `retrieval: Literal["lexical", "hybrid"]` (stays `lexical`), `min_similarity` Decimal `"0.30"` in [0, 1], `rrf_k` 60 (int >= 1), `keyword_weight` and `meaning_weight` Decimal `"1"` (>= 0), `query_timeout_seconds` Decimal `"2"` (> 0), `prepare_timeout_seconds` 60 (int > 0), `retry_after_seconds` 60 (int > 0), `passage_text: Literal["titled", "untitled", "sentences"]` = `titled`. Bump `version` to `2026-12-02.1`, replace the comment on `retrieval`, and cite `specs/001-hybrid-guideline-search/research.md` R10 as the basis in `source`.
- [X] T012 [P] Create `backend/tests/rag/test_fusion.py` for a pure function: fused score is the sum of `weight / (rrf_k + rank)` over the rankings a passage is in; a passage in both appears once; section-named passages come first, the rest are ordered by fused score; every hit `search()` returns is kept, and meaning-only passages fill only the remaining places up to `k`; ties broken by passage ID; `found_by` holds `section`, `words`, `meaning` as applicable.
- [X] T013 Create `backend/app/rag/hybrid.py` with that pure fusion function (no I/O, no model). In `backend/app/rag/store.py` add to `Hit` the defaulted fields `similarity: float | None = None`, `fused: float | None = None`, `found_by: tuple[str, ...] = ()`; split `search()` into private helpers returning the section hits and the uncut keyword hits that pass `min_coverage`, so both `search()` and fusion use them. `search()` results must not change, except that `found_by` is now `("section",)` or `("words",)`.
- [X] T014 [P] Create `backend/tests/rag/fakes.py`: a fake embedder factory for the gateway whose vector for a text is chosen by substring rules given by the test (1024 values), which counts calls and can be told to raise or to sleep; and an in-memory vector repository for T015.
- [X] T015 Create `backend/app/rag/vectors.py`: a `VectorRepository` protocol with `async sync(parts, model, embed) -> vectors by (passage_id, part_no)`; `parts` carry passage ID, part number, source ID, section, heading and text; only parts with no row, another `content_hash` (SHA-256 hex of the text) or another `embedding_model` are passed to `embed`; rows of passages not given are left alone. It returns vectors only for the parts given whose stored `content_hash` and `embedding_model` match, so a removed passage, or a part left over when a passage gets shorter, is never read. Implement `PostgresVectorRepository` with its own session from `get_sessionmaker()`: one transaction that first takes `pg_advisory_xact_lock(hashtext('rag_chunks'))`, then reads, embeds, upserts (setting `updated_at`) and commits.
- [X] T016 Create `backend/app/rag/meaning.py` with `MeaningIndex(store, gateway, repository, clock=time.monotonic)`: states `idle`, `preparing`, `ready`, `failed` with `reason`, `model` (`<provider>:<model>`) and `last_attempt`; a `parts()` function building the text to embed for `passage_text`: `titled` = `"<source title> | <section> <heading>\n<text>"`, `untitled` = `"<section> <heading>\n<text>"`, `sentences` = one part per sentence, each prefixed `"<heading>: "`; `async prepare()` that syncs through the repository and the gateway (`embed_passages`) within `prepare_timeout_seconds` and becomes `ready` only if every loaded passage has a current vector; `async matches(question, allowed)` returning `(passage_id, similarity)` for passages with cosine similarity >= `min_similarity` (best part per passage), highest first, embedding the question with task `embed_query` within `query_timeout_seconds`.
- [X] T017 Add to `RagStore` in `backend/app/rag/store.py`: attribute `meaning` (default `None`) and `async retrieve(question, source_set="all", k=None) -> Retrieval`, where `Retrieval` has `hits` and a `record` as in data-model.md "Search record" (`mode` `hybrid` or `keyword_only`; `reason` one of `disabled`, `not_prepared`, `preparing`, `service_error`, `timeout`, `model_mismatch`, or none; `model`; `settings_version`; per passage `passage_id`, `found_by`, `score`, `similarity`, `fused`). With no ready meaning index the hits are exactly `search()`. With one, fuse (T013) the section hits, the keyword hits and the meaning matches, within the source set and `k` or `top_k`.

**Checkpoint**: a store with a fake meaning index returns fused results; one without behaves as today.

## Phase 3: User Story 1 - Ask in my own words (P1) MVP

**Goal**: the assistant finds passages for reworded questions and answers with citations.

**Independent test**: with a fake embedder, a reworded question with no shared words returns the
expected passage and the answer cites it.

- [X] T018 [P] [US1] Create `backend/tests/rag/test_meaning_search.py`: "How old can a paycheck slip be?" returns nothing from `search()` and returns `fnma-sg.B3-3.1-02` from `retrieve()` with a fake vector above the cut-off, `found_by == ("meaning",)`; below the cut-off it returns nothing; with a source set only that set's passages return; `ask()` then calls the answer model with that passage and keeps a sentence citing it; for a question where nothing passes, the answer model is not called; for a case-aware question (`case_facts` given) the only text sent for embedding is the question, never a case fact.
- [X] T019 [P] [US1] In `backend/tests/db/test_rag_chunks.py` add: `MeaningIndex.prepare()` with `PostgresVectorRepository` and a fake embedder embeds all passages the first time and none the second; changing one passage's text re-embeds only it; changing the model re-embeds all; after a passage is removed, or shrinks under `passage_text: sentences`, its old rows are not returned and never match a question.
- [X] T020 [US1] In `backend/app/rag/answer.py` replace `store.search(...)` with `await store.retrieve(...)`; add `similarity`, `fused` and `found_by` to each `retrieved` entry; add a `search` field to `CheckedAnswer` holding the full search record, passage list included, and remove it in `public()`. Citation checks stay unchanged.
- [X] T021 [US1] Add `enable_meaning_search(store, gateway=None, repository=None)` (returns at once when `retrieval` is `lexical`; otherwise attaches a `MeaningIndex` with the given or default gateway and the given repository or `PostgresVectorRepository`, and starts `prepare()` as a background task whose reference is kept; never raises) and `async prepare(store)` (the same but awaited, returning the state) to `backend/app/rag/meaning.py`.
- [X] T022 [US1] Call `meaning.enable_meaning_search(get_rag_store())` (through the module attribute) in `lifespan` in `backend/app/main.py` and in `startup` in `backend/app/worker.py`. In `backend/tests/conftest.py` add an autouse fixture that replaces `app.rag.meaning.enable_meaning_search` with a no-op, so no test calls a provider at startup.
- [X] T023 [US1] Update `backend/app/rag/ask.py`: await `prepare(store)` when `retrieval` is `hybrid`, use `retrieve()` for `--search-only`, and print each hit's keyword score, similarity and `found_by`, then the search mode and reason.

**Checkpoint**: US1 works in tests. It stays off in the running app until T044.

## Phase 4: User Story 2 - Exact references and terms still work (P1)

**Goal**: section numbers and the source's own terms are found at least as reliably as today.

**Independent test**: the 16 existing questions and section-number questions give the expected
results with meaning search attached.

- [X] T024 [P] [US2] Create `backend/tests/rag/test_exact_terms.py` with a fake meaning index: "What does 1024.41(b) require?" returns `reg-x-1024-41.b` first even when meaning ranks others higher; a section outside the chosen source set is not returned; for each of the 14 answerable questions in `app/rag/evaluate.py`, every passage `search()` returns is still in `retrieve()` however many other passages meaning matches, and when `search()` already returns `top_k` hits no meaning-only passage is added; an empty question and one of only common words return nothing and the fake embedder is not called; a passage never appears twice.
- [X] T025 [P] [US2] Create `backend/tests/rag/test_search_callers.py`: no file under `backend/app` outside `app/rag` calls `store.search(` or `get_rag_store().search(`.
- [X] T026 [US2] Make T024 pass in `backend/app/rag/store.py`: when a question has no search words and names no section, return no hits without embedding. Apply the rule of research R4: every hit `search()` returns is always kept, and meaning-only passages fill only the remaining places.

**Checkpoint**: `uv run python -m app.rag.evaluate` still reports 14/14 and 2/2.

## Phase 5: User Story 3 - The research agents benefit too (P2)

**Goal**: the guideline researcher and the classic Researcher use the same search, and their records
show how passages were found.

**Independent test**: the researcher's tool, given a store with a fake meaning index, returns a
passage found only by meaning, may cite it, and records the mode.

- [X] T027 [P] [US3] In `backend/tests/agents/test_tools.py` add: `search_passages` returns a meaning-only passage and adds it to `ToolContext.retrieved`; its data has `found_by` and `similarity`; its summary names the mode (and reason when `keyword_only`) and each passage ID with how it was found and its scores, and contains no passage or query text; with nothing found it still says "no supporting passage found".
- [X] T028 [P] [US3] In `backend/tests/db/test_agent_research.py` add: the classic Researcher's `agent_runs.output` has `searches`, one entry per question with `key`, `mode`, `reason`, `model`, `settings_version` and `passages` (each with `passage_id`, `found_by`, `score`, `similarity`, `fused`), including passages retrieved but not cited; a report built with meaning search cites only passages returned in that run. In `backend/tests/db/test_agent_tool_audit.py` add: the stored `result_summary` of `search_passages` holds the mode.
- [X] T029 [US3] In `backend/app/agents/tools/guidelines.py` use `await ctx.store.retrieve(...)`; add `found_by` and `similarity` to each passage's data; write the summary as in contracts/search-interface.md "Records", for example `2 passages [hybrid]: <id> (words 4.21, meaning 0.41), <id> (meaning 0.33)` or `no passages [keyword_only: timeout]`. Keep the tool descriptions as they are in the working copy.
- [X] T030 [US3] In `backend/app/agents/workflow.py` (`run_research`) add `searches` to the output: each question's `key` plus the answer's full `search` record, passage list included. Check that `backend/app/agents/lm.py` and `backend/app/agents/underwriting.py` pass it through unchanged.

**Checkpoint**: `uv run pytest tests/agents tests/db/test_agent_research.py tests/db/test_agent_tool_audit.py` passes.

## Phase 6: User Story 4 - Search keeps working without meaning search (P2)

**Goal**: any failure gives exactly the keyword results, says why in the record, and recovers
without a restart.

**Independent test**: with a failing fake embedder, every evaluation question returns the same hits
as `search()`.

- [X] T031 [P] [US4] Create `backend/tests/rag/test_fallback.py`: for each of lexical setting, not prepared, preparing, provider error, query slower than `query_timeout_seconds`, preparation slower than `prepare_timeout_seconds`, one passage without a vector, a changed model, and configured dimensions other than 1024: `retrieve()` returns exactly `search()`, `mode` is `keyword_only`, the matching `reason` is set, nothing is raised, and no log line holds passage or question text. In the same file test startup with the service down (user story 4, scenario 4): import `enable_meaning_search` at module level, so the T022 fixture does not replace it; with `retrieval` `hybrid` and a gateway that raises, it returns without error, preparation ends `failed` and `retrieve()` equals `search()`; and with that function restored on the module and `get_gateway` made to raise, `app.main.lifespan` starts and stops without error.
- [X] T032 [P] [US4] Create `backend/tests/rag/test_retry.py` with a fake clock: after a failed preparation a search before `retry_after_seconds` starts nothing; after it, one search starts exactly one background attempt and itself returns keyword results without waiting; once the attempt succeeds the next search is `hybrid`; two searches at once start one attempt.
- [X] T033 [P] [US4] In `backend/tests/db/test_rag_chunks.py` add: two `prepare()` runs started together on the same database embed each passage once and leave one row per (`passage_id`, `part_no`). Use committed transactions on a fresh test database, not the rolled-back fixture.
- [X] T034 [P] [US4] In `backend/tests/db/test_guideline_ask_api.py` add: the `guideline.asked` audit event has `after.search` with `mode`, `reason`, `model`, `settings_version`, and each `after.retrieved` entry has `found_by`, `similarity`, `fused`; with meaning search failing the endpoint answers 200 and `mode` is `keyword_only`; the API response has no `search` field.
- [X] T035 [US4] In `backend/app/rag/meaning.py` and `backend/app/rag/store.py` implement what T031 to T033 need: a configured dimension other than `EMBEDDING_DIMENSIONS` or a model different from the index's gives `model_mismatch` (and starts a new preparation); a failed state reports its failure reason; `retrieve()` catches every meaning-search exception and logs its class name only; a search on a failed or idle index starts one background attempt when `retry_after_seconds` has passed.
- [X] T036 [US4] In `backend/app/api/routers/guidelines.py` add `search` to the `after` of the `guideline.asked` audit event: `answer.search` without its passage list, which `after.retrieved` already holds. No schema or `contracts/openapi.yaml` change.

**Checkpoint**: US4 passes; all existing tests still pass.

## Phase 7: User Story 5 - Show whether it is better (P3)

**Goal**: a fair comparison on a reviewed set, then the decision to switch hybrid on.

**Independent test**: the evaluation prints keyword, meaning and hybrid results side by side.

- [X] T037 [US5] Claude drafts `backend/app/rag/eval_reworded.yaml` before any tuning and without looking at similarity scores: top keys `reviewed_by: null`, `frozen_on: null`, `questions:` with `question`, `source_set`, `expected` (passage IDs, any counts; empty = no support). At least one rewording, in other words than the source, for each of the 14 answerable questions in `app/rag/evaluate.py`, and at least 4 uncovered questions close to the sources' subject. Exclude the five questions under "Context" in spec.md and the five probes listed in `research.md` R2's measurement (cryptocurrency holdings, veterans loan funding fees, property tax bill, flood insurance, weather).
- [ ] T038 [US5] **Person's task**: Abhay or Amogh reviews `backend/app/rag/eval_reworded.yaml` and fills `reviewed_by` and `frozen_on`. For each question check that (1) an underwriter or loss mitigation specialist would plausibly type it; (2) `expected` lists every loaded passage that answers it; (3) source terms appear where a person would naturally use them, neither forced in nor avoided; (4) an uncovered question is close to the sources' subject and no loaded passage answers it. Do not run any search on a question while reviewing, or change one because of a search result. T043 must not start before this. After it, the questions are not edited.
- [X] T039 [P] [US5] Create `backend/tests/rag/test_evaluate.py`: the reworded file loads and has at least 14 answerable and 4 uncovered entries with existing passage IDs; a pure function computes SC-002 (keyword misses; how many of them hybrid finds; pass when at least half, rounded up, and no keyword hit lost) and SC-003; the report says `unreviewed` when `reviewed_by` or `frozen_on` is empty; modes work with a fake embedder.
- [X] T040 [US5] Extend `backend/app/rag/evaluate.py` per contracts/search-interface.md "Command line": `--mode keyword|meaning|hybrid|all` (meaning = meaning matches only, no section lookup or keywords); both question sets; per mode retrieval hit rate, no-support accuracy and per-question result with similarity; the SC-001, SC-002 and SC-003 figures; whether "How old can a paycheck slip be?" (user story 1, scenario 1) retrieves `fnma-sg.B3-3.1-02` or `fhlmc-guide.5302.2`, reported apart from SC-002; `--answers` works with the hybrid mode. Use the in-memory vector repository (move it from `tests/rag/fakes.py` into `app/rag/vectors.py`) so evaluation needs no database.
- [X] T041 [US5] Add `--sweep` to `backend/app/rag/evaluate.py`: for each `passage_text` value and for cut-offs 0.20 to 0.40 in steps of 0.01, print the SC-001, SC-002 and SC-003 figures and the user story 1 example's result, embedding each text and question once. Test the table shape in `backend/tests/rag/test_evaluate.py`.
- [X] T042 [P] [US5] In `backend/tests/llm/test_live_providers.py` add a `live` Bedrock test: `Gateway.embed` with `amazon.titan-embed-text-v2:0` returns 1024-value vectors for two documents and one query. Run `uv run pytest -m live -k embed`.
- [ ] T043 [US5] Tune (needs T038; costs a small Bedrock amount): run `uv run python -m app.rag.evaluate --sweep`. Choose in the order of research R3 the simplest `passage_text` and a cut-off that meet SC-001, SC-002 and SC-003 and retrieve a pay stub passage for "How old can a paycheck slip be?" (user story 1, scenario 1), preferring the middle of the passing range. Record the table, the choice and the width of the passing range in `specs/001-hybrid-guideline-search/research.md`. **If nothing passes, stop and report to Abhay; do not loosen SC-003 or edit the questions.**
- [ ] T044 [US5] Only if T043 passed: in `backend/config/rag.yaml` set the chosen `min_similarity` and `passage_text` and `retrieval: hybrid`, bump `version`, and note the measurement in the comments. In the same change, update the assertion on `retrieval` in `tests/rag/test_rag_settings.py`; any other test that needs keyword-only search sets `lexical` itself. Run `uv run pytest` and `uv run python -m app.rag.evaluate --mode all`.
  - Note (2026-12-03): at Abhay's request `retrieval: hybrid` and `min_similarity: "0.27"` were committed as an untuned demo setting before T038 and T043. This task stays open: T043 still chooses the setting.

**Checkpoint**: hybrid search is on, with its measured results recorded.

## Phase 8: Polish

- [X] T045 [P] Rewrite "Guideline retrieval (Feature 5)" in `docs/architecture.md`: both searches, fusion, startup preparation and retry, fallback, records, and the departure from Feature Design 5.4, 5.5 and 5.7.
- [X] T046 [P] In `docs/build-log.md` update D1 to say migration 0034 and the `llm.yaml` change are done, and record the fake embedder used in tests as a stand-in that never runs in the app.
- [X] T047 Run from `backend/`: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy app`, `uv run pytest` (golden tests green); from the repo root `npx @redocly/cli lint contracts/openapi.yaml`.
- [ ] T048 After T044, or after T043 stops with no passing setting, run the scenarios in `specs/001-hybrid-guideline-search/quickstart.md` as its prerequisites describe. Report each result, including any not run and why.

- [X] T049 [US4] Found while trying the app: when preparation has nothing to embed, send one passage as a throwaway query (`embed_warm_up`) so the first question after a restart is not lost to `query_timeout_seconds`. Test first in `backend/tests/rag/test_warm_up.py`.

## Dependencies

```text
Phase 1 ──> Phase 2 (A, B, C) ──> US1 ──> US4
                              ├──> US2
                              └──> US3
US1 + US2 + US4 ──> US5 (T037 ──> T038 review ──> T043 ──> T044) ──> Phase 8
T043 ──> (T044, or stop) ──> T048
```

- Phase 2 order: T004 → T005 → T006; T008 → T009; T010 → T011; T012 → T013; T014 → T015 → T016 →
  T017.
- US3 needs T020 for the classic Researcher's records (T030).
- T037 can be drafted any time after Phase 1, so the review does not wait.

## Parallel opportunities

| Where | Together |
|---|---|
| Setup | T002, T003 |
| Foundational | Part A, part B (T008, T009) and T010 to T013 |
| US1 | T018, T019 |
| US2 | T024, T025 |
| US3 | T027, T028 |
| US4 | T031, T032, T033, T034 |
| US5 | T039, T042 |
| Polish | T045, T046 |

## Implementation strategy

- **MVP**: Phases 1 to 4 (US1 and US2, both P1). It proves the search with a fake embedder and
  changes nothing in the running app, because `retrieval` stays `lexical`.
- **Then**: US4 (needed before switching on), US3, then US5, which decides whether hybrid is
  switched on.
- **Early warning**: research R2 shows SC-002 is at risk. Draft the reworded set (T037) early and
  get it reviewed, so tuning can start as soon as US1 and the evaluation exist.
