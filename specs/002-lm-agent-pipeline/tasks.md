---
description: "Task list for the end-to-end agentic loss mitigation pipeline"
---

# Tasks: End-to-End Agentic Loss Mitigation Pipeline

**Input**: design documents in `specs/002-lm-agent-pipeline/`: [spec.md](spec.md),
[plan.md](plan.md), [research.md](research.md) (decisions R1 to R21),
[data-model.md](data-model.md), [contracts/http-api.md](contracts/http-api.md),
[contracts/agents-tools-skills.md](contracts/agents-tools-skills.md),
[quickstart.md](quickstart.md).

**Tests**: required. CLAUDE.md rule 9 and constitution VIII: write the tests of a block first, see
them fail, then implement. `backend/tests/golden` must stay green.

## Rules for every task

- Run backend commands from `backend/`: `uv run pytest`, `uv run mypy app`,
  `uv run ruff check . && uv run ruff format --check .`.
- Never write "approve", "deny", "offer", "eligible" or "qualifies" (or forms of them) in UI text,
  prompts, templates, skills, settings or report output. The only exceptions are a prompt's own
  sentence banning them and the detection phrase lists in settings.
- Money and ratios are `Decimal`; every calculation returns `{value, working}`.
- Only `backend/app/llm` imports a provider SDK (this rules out LangChain's `@tool`); `langgraph`
  only in `backend/app/agents`; every model call goes through `app.llm.gateway`.
- Rows are only added; a correction keeps the original with who, when and why, and writes an audit
  event with `app.services.audit.record`. Logs hold IDs, never document or borrower text.
- Every setting file has `version`, `label` (`illustrative` or `authoritative`) and `source`.
- A task marked **(own PR)** is a migration or a contract change: its own small PR, merged before
  the code that uses it. Commit, push or open a PR only when Abhay asks.
- Every new table: `id` UUID key, `case_id`, `tenant_id`, `created_at`; a `BEFORE INSERT` trigger
  `<table>_set_tenant` calling `set_tenant_from_case()` (migration 0030); row-level security
  enabled and forced with the `tenant_isolation` policy (rule text as in migration 0033); an index
  on every foreign key column except "who did it" columns listed in
  `tests/db/test_foreign_key_indexes.py` (`by` and `recorded_by` are not listed there, so index
  them or add them to that list); the table added to `D1_TABLES` in `tests/db/test_migration.py`;
  the policy count in `tests/db/test_row_level_security.py` raised (26 today); models matching the
  migration; a working downgrade.
- Every new endpoint: an entry in `tests/db/test_endpoint_matrix.py` (`ENDPOINTS`; actions are
  `ONLY_LM`), a success test elsewhere in `tests/db/` that names its path, and a contract entry
  (`tests/api/test_contract_covers_served.py`).
- Migration numbers assume 0035 is next; use the next free number at the time.
- Use `docs/build-log.md` whenever a seed, mock or stand-in is added.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel with the other [P] tasks next to it (different files, no unfinished
  dependency)
- **[US1] to [US6]**: the user story in spec.md

---

## Phase 1: Setup (ground)

**Purpose**: clear what blocks building, and make the demo case match the Feature Design.

- [x] T001 Ask Abhay to confirm that the team agreed departures D1 to D7 and the plan choices R13 (holding the borrower status update is our illustrative choice), R16 (re-run the report after an override before sign-off), R18 (extra demo pay stub) and the stricter rule that borrower-facing free sections name no option; record the date and answer under "Departures from the Feature Design" in `specs/002-lm-agent-pipeline/spec.md`. Do not start T002 onwards until recorded
- [x] T002 Check that `origin/main` holds migrations up to 0034 in `backend/app/db/migrations/versions/` (on 2026-12-03 it stopped at 0009, while 0010 to 0034 are only on `feat/abhay/speckit-setup`). If not, tell Abhay that this work must reach `main` first, because T012 is a migration PR on top of 0034. Then, if Abhay asks, create branch `feat/abhay/lm-agents`. Never commit `bash.exe.stackdump`. **Result 2026-12-03**: `origin/main` still stops at 0009. Abhay chose to keep working on `feat/abhay/speckit-setup`, so no new branch; **(own PR)** tasks are separate commits here, to be split into PRs when he asks, and the earlier work must reach `main` before the T012 PR
- [X] T003 [P] Write failing tests first: in `backend/tests/data/test_scenarios.py` expect 9 Angela documents (today 8), pay stub periods 2026-09-01 to 2026-09-15 and 2026-09-16 to 2026-09-30, and that `app.services.completeness.evaluate` with checklist `pillar2-hardship@1` over her scenario leaves exactly one outstanding item, `bank_statements_2_months`; in `backend/tests/db/test_demo_stories.py` change the document count from 8 to 9 and assert the budget and rules figures there are unchanged; update her document counts in `backend/tests/data/test_defects.py` (8 to 9) and `backend/tests/data/test_generation.py` (9 to 10, the scan included)
- [X] T004 Add document `pay_stub_2026-09-15` to `data/synthetic/scenarios/angela_whitfield.json`, copying `pay_stub_2026-09-30` with: `period_start` 2026-09-01, `period_end` 2026-09-15, `pay_date` 2026-09-15, `period_number` 17; current amounts unchanged (gross 2100.00, deductions 425.00, net 1675.00, matching the 15 September payroll deposit); year to date: regular and gross 44100.00, federal 4601.00, state 1650.35, Social Security 2734.20, Medicare 639.45, deductions 9625.00, net 34475.00. Bump the scenario `version` to `2026-12-03.1`, regenerate documents as the data tests require, and make T003 and `backend/tests/golden` pass (documented gross monthly income stays 4200.00)
- [X] T005 [P] Add a failing test to `backend/tests/db/test_seed.py` (a user `lm_reviewer`, name "Demo Loss Mitigation Reviewer", role `loss_mitigation`, can sign in), then add it to `DEMO_USERS` in `backend/app/db/seed.py`, correct the "one demo user per role" comment there and the "three users" wording in `backend/app/db/reset_demo.py`, and add a dated seed entry to `docs/build-log.md`

**Checkpoint**: Angela's checklist shows one missing item; two loss mitigation users exist.

---

## Phase 2: Foundational (blocks every story)

**Purpose**: prove the two graph risks, add the pipeline tables and the pipeline settings.

- [X] T006 [P] Write failing tests in `backend/tests/db/test_agent_checkpoint_saver.py`: `PgCheckpointSaver(session, commit=True)` commits the session after `aput` and after `aput_writes`, so rows written in the same transaction and the checkpoint survive a later rollback; with the default `commit=False` behaviour is unchanged
- [X] T007 Add the `commit: bool = False` option to `PgCheckpointSaver` in `backend/app/agents/checkpoint.py` (commit inside the shared lock; research R3) and update the module docstring
- [X] T008 Write `backend/tests/db/test_case_graph_interrupt.py`: a small LangGraph graph using `PgCheckpointSaver(commit=True)` calls `interrupt()`; a new session and a new saver resume it with `Command(resume=...)`; the nodes before the interrupt do not run again. This is the first proof that our saver carries an interrupt (research R20). If it fails, fix `backend/app/agents/checkpoint.py` (pending writes) before going on
- [X] T009 In the same file add a test that a second graph invoked from inside a node, with its own `thread_id`, stores its checkpoints under that thread and namespace `""` and does not inherit the outer graph's configuration or interrupts. If LangGraph treats it as a sub-graph, add a helper in `backend/app/agents/graph.py` that runs the inner graph in a fresh `contextvars` context, and use it in T028
- [X] T010 [P] Write failing tests in `backend/tests/services/test_lm_pipeline_config.py`: the settings load and are labelled; "Sample Investor A" maps to `sample_investor_a_v1`; an unmapped investor (including "Not held in the SAP replica", research R21) returns none; unknown keys are refused; the loss mitigation checklist ID comes from the settings
- [X] T011 Create `backend/config/lm_pipeline.yaml` (version, label `illustrative`, source "specs/002-lm-agent-pipeline/research.md"; `rule_sets: {"Sample Investor A": sample_investor_a_v1}`; `checklist: pillar2-hardship@1`) and its strict Pydantic loader in `backend/app/services/lm_pipeline_config.py`, with `rule_set_for(investor) -> LoadedRuleSet | None` using `load_rule_set` from `backend/app/services/rules_config.py`. Later tasks add sections to the same file
- [X] T012 **(own PR)** Migration `backend/app/db/migrations/versions/0035_lm_pipeline.py` with enums in `backend/app/db/enums.py`, new models in `backend/app/db/models/lm_pipeline.py` (registered in `models/__init__.py`) and the schema tests, test first in `backend/tests/db/test_lm_pipeline_tables.py`. Changes: `analysis_runs.feature` CHECK adds `lm_pipeline`, `lm_communication`; `agent_runs.agent` and `agent_tool_calls.agent` CHECKs add `regulation_researcher`, `communications_drafter` (`AgentRunName` only; `AgentName` unchanged); `agent_runs.skills JSONB NULL` (list of `name@version`); `config_versions.kind` CHECK adds `pipeline_settings`. Table `case_stage_records`: `pipeline_run_id` FK `analysis_runs`, null ("null when written by a refresh outside a pass"); `stage` enum `intake`, `documents`, `hardship_reading`, `budget`, `confirmation`, `rules`, `research`, `report`; `outcome` enum `done`, `waiting`, `blocked`, `failed` (Python name `CaseStageOutcome`, `StageOutcome` is taken in `services/pipeline.py`); `input_fingerprint char(64)`; `output_run_id` FK `analysis_runs`, null; `detail jsonb` ("reason codes and IDs only, never document text"); `created_by` FK `users`, null ("null for the system"). Table `report_annotations`: `report_id` FK `reports`; `section` enum `waterfall`, `lender_view`, `borrower_situation`, `options`, `missing_information`, `compliance_points`, `items_for_human_review`; `text`; `created_by`. Downgrade deletes rows carrying the new values. Update `docs/database-schema.md`

**Checkpoint**: interrupts and nested graphs are proven; tables and settings exist.

---

## Phase 3: User Story 1 - Run a case through the stages, with a stop for my judgement (Priority: P1) 🎯 MVP

**Goal**: one start runs the code-safe stages, pauses for four confirmations, applies the rules and
lender view, writes today's report, and shows stages and an event log.

**Independent Test**: start the pipeline on Angela with documents uploaded, confirm the four items,
and get rule results, lender view (foreclosure loss 16,310.00, modification cost 13,893.00,
difference 2,417.00), a report and an event log with no other manual step (quickstart phase 1).

### Contract

- [X] T013 [US1] **(own PR)** In `contracts/openapi.yaml` add `POST /cases/{case_id}/lm-pipeline` (202 `{job}`), `GET /cases/{case_id}/lm-pipeline` (200 `Pipeline`), `GET /cases/{case_id}/lm-pipeline/events?cursor=&limit=` (200 `{events, next_cursor}`) with the `Pipeline` and `Event` shapes in `specs/002-lm-agent-pipeline/contracts/http-api.md`; add `resumed_job: Job | null` to the confirmations response; add `409 no_rule_set` and `409 no_loan_record` to `POST .../lm-recommendation`; add `report_out_of_date: boolean` to `GET .../lm-recommendation/latest`; add `current: boolean` (default true) to each recommendation sign-off; add `409 out_of_date` to its sign-off. Run `npx @redocly/cli lint contracts/openapi.yaml`

### Tests (write first)

- [X] T014 [P] [US1] `backend/tests/db/test_case_stages.py`: fingerprints are stable and built from IDs and versions only, per the table in research R4; stage status is one of `not_started`, `running`, `done`, `out_of_date`, `waiting`, `blocked`, `failed`; a corrected field makes the later stages `out_of_date`
- [X] T015 [P] [US1] `backend/tests/db/test_case_pipeline.py` with fake reader, labeller and gateway: spec story 1 scenarios 1 to 5 on Angela; no rule uses an unconfirmed duration or intent; target payment 1470.00; loan modification conditions met; repayment plan, forbearance and payment deferral not met; short sale and deed-in-lieu not reached; a restarted worker resumes after confirmation without repeating a stage; a failed report stage resumes without repeating finished stages; a second start returns the running job; a start while a pass is paused resumes that pass and creates no second one; documents still processing end the pass `blocked`; no loan record, unmapped investor, no hardship letter and missing borrower names or reference date each end `blocked` with a reason; a quote that fails verification shows at the pause; incomplete but readable documents continue, with conditions that need missing facts "not evaluable" and the gaps listed
- [X] T016 [P] [US1] `backend/tests/db/test_case_refresh.py`: after a field correction, document type change, checklist override, budget adjustment and hardship confirmation the code-only stages recalculate with zero gateway calls; the report shows out of date and earlier versions remain; a completeness override survives the recalculation; a stage waiting on out-of-date AI work (budget after an unlabelled new statement) is marked, not recalculated; a change made during a pass or during a report run leaves its results out of date; the budget stage is not out of date merely because it labelled new transactions itself; rules are not recalculated while the confirmation is unfinished or the hardship reading is out of date, and are marked out of date; re-running only the Writer or Critic on out-of-date research leaves the report out of date and refused at sign-off; sign-offs of an out-of-date report read `current: false`; an override does not make the rules stage out of date
- [X] T017 [P] [US1] `backend/tests/db/test_lm_pipeline_api.py` and `backend/tests/api/test_contract_alignment_lm_pipeline.py`: the three endpoints, their roles (underwriter 404, administrator 403 on start), event paging, no document text in event summaries, `409 no_rule_set`, `409 no_loan_record`, `report_out_of_date`, `409 out_of_date` on sign-off; add the endpoints to `backend/tests/db/test_endpoint_matrix.py`

### Implementation

- [X] T018 [US1] `backend/app/services/case_stages.py`: the single place that computes input fingerprints (SHA-256 per stage, inputs as research R4), reads the newest `case_stage_records` row per stage, appends records, and derives current status and `next_action` (`start`, `confirm`, `provide`, `rerun`, `review`, `none`). Out of date is computed, never stored. A fingerprint is taken before the stage reads its inputs, and the record is appended with that value; where a stage writes one of its own inputs (the budget's transaction labels), it writes that first, then takes the fingerprint, then computes. Condition overrides are not a rules input (they change the research inputs). Besides its own fingerprint, a stage from budget onwards is out of date while an earlier one among hardship_reading, budget, confirmation, rules or research that it depends on has a record and is not `done` for its current inputs
- [X] T019 [US1] Rule set selection (research R7): in `backend/app/services/recommendation_runs.py` choose the rule set from the loan record's investor via `lm_pipeline_config.rule_set_for`, raising a typed error for no loan record or no mapping; keep the `rule_set` argument for tests; map the errors to `409 no_loan_record` and `409 no_rule_set` in `backend/app/api/routers/lm_recommendation.py` before queueing. Seed a loan record in any existing test that now needs one
- [X] T020 [US1] In `backend/app/services/completeness_runs.py` let `run_completeness` take an optional user (system runs record role `worker`) and carry a person's item overrides to the new result when the item's computed status is unchanged, keeping who, when and why
- [X] T021 [US1] In `backend/app/services/hardship.py` extract the body of `run_hardship_job` into `read_letter(session, case_id, user_id, reader)` (store the profile) and `build_budget(session, run, labeller, cfg)`, so the job and the pipeline share them; behaviour of the existing endpoint unchanged
- [X] T022 [US1] `backend/app/services/case_pipeline.py`: record the versions of `lm_pipeline.yaml` (kind `pipeline_settings`) and the rule set on the pass; one idempotent runner per stage (skip when the newest record is `done` for the current fingerprint; take the fingerprint before reading inputs (T018); commit its own work; append a record and audit `lm.stage_<stage>`). Code-only stages run inside `case_lock` for that stage only; no lock is held across a model call. The budget stage also audits `lm.budget_labelled` (counts and prompt ID, no transaction text) when it calls the labeller. intake: loan record and rule set, else `blocked`. documents: no document read, or documents still processing -> `blocked` with the reason; run completeness with the checklist named in `lm_pipeline.yaml`. hardship_reading: current means a `model` reading of the current letter, its active extraction and the current prompt ID (a seeded sample is not a reading); else read; no letter -> `blocked`. budget: `build_budget`. confirmation: `done` only when all four items of the current profile are confirmed. rules: `run_recommendation_rules`, only when the fingerprint changed. Output per stage: loan record, completeness run, hardship run, hardship run, hardship profile, recommendation run, recommendation run, report
- [X] T023 [US1] In `backend/app/services/case_pipeline.py` add `refresh_code_stages(session, case_id)` (research R5): only for loss mitigation cases with a pipeline run; recalculates completeness, budget (no labeller), rules and lender view where their fingerprints changed; a stage whose hardship reading, budget or confirmation is not current (T018) is left alone and shows as out of date; holds `case_lock` for each stage it recalculates; never calls a model; a failure is logged and never fails the person's action
- [X] T024 [US1] Call `refresh_code_stages` after the commit in: document processing reaching ready (`backend/app/services/pipeline.py`), `review_field` and `set_document_type` (`backend/app/services/review.py`), `set_override` (`backend/app/services/completeness_runs.py`), `adjust_line` (`backend/app/services/budget_runs.py`) and `confirm_items` when no pass is paused (`backend/app/services/hardship.py`)
- [X] T025 [US1] Out-of-date reports: in `backend/app/services/case_stages.py` add `report_is_out_of_date(report)` (its stage record fingerprint differs, or its research is out of date; for a report with no record: not on the newest waterfall run, or a condition override newer than the report). In `backend/app/services/reports.py` make `load_waterfall_view` fall back to the newest earlier report, add `report_out_of_date` to `LmRecommendationOut` in `backend/app/api/schemas/reports.py`, and refuse sign-off of such a report with `409 out_of_date` in `backend/app/services/review_conditions.py`. Sign-offs already recorded on an out-of-date report are returned with `current: false` and the recommendation is not shown as signed off (computed; no row changes). Update tests in `backend/tests/db/test_report_review_api.py` that sign off after an override so they run research and report again first
- [X] T026 [US1] In `backend/app/agents/lm.py` take the research and report fingerprints before the run reads its inputs, keep them in the report graph state, and write the stage records in `finalize` with those values (pipeline run ID when inside a pass, else null), so a report re-run outside the pipeline is also current. Write the `research` record only when research ran in that run; a Writer-only or Critic-only re-run writes the `report` record against the existing research record; run the LM report graph with `PgCheckpointSaver(commit=True)` by passing the option through `run_graph` in `backend/app/agents/graph.py` (underwriting unchanged)
- [X] T027 [US1] `backend/app/agents/case_graph.py` (research R1, R6; graph in contracts/agents-tools-skills.md): nodes intake -> documents -> hardship_reading -> budget -> confirmation -> rules -> report_graph; state holds only IDs, stage outcomes and reasons; `thread_id` is the `lm_pipeline` run; routing is code and the graph calls no model itself; confirmation is the only pause and the only stage with outcome `waiting`; any `blocked` or `failed` stage ends the pass; confirmation calls `interrupt()` while any of the four items is unconfirmed, re-reads the database on resume and goes back to the first out-of-date earlier stage
- [X] T028 [US1] In `backend/app/agents/case_graph.py` implement report_graph: skip when research and report records are current; resume the waterfall run's report graph (`run_lm_agents(resume=True)`) when it has an unfinished checkpoint whose stored research fingerprint (T026) equals the current one, else run it afresh; use the T009 helper if needed; without a model (`PIPELINE_LLM=fake` and no injected gateway) mark the stage `failed` with reason "no model configured"
- [X] T029 [US1] Jobs: in `backend/app/agents/jobs.py` add `start_pipeline` (one queued or running `lm_pipeline` job per case, reuse the `active_window_seconds` rule and `case_lock` from `agents/prerequisites.py`), `run_pipeline_job_lm` (new or continued `analysis_runs` row with feature `lm_pipeline`; run status `running` while paused, `succeeded` or `failed` at the end; at a pause the job itself ends successfully, so no job is active; `start_pipeline` on a paused pass queues a resume of that pass, which re-checks the earlier stages and pauses again if items are still unconfirmed; progress per stage on the job row; a failure keeps committed checkpoints) and `queue_resume`; stop `run_agents_job` rolling back loss mitigation checkpoints. Register the function in `backend/app/worker.py` and its name in `backend/app/services/queue.py`
- [X] T030 [US1] When `confirm_items` leaves all four items confirmed and a pass is paused, queue the resume job and return it: change `backend/app/api/routers/hardship.py` and `backend/app/api/schemas/hardship.py` (`resumed_job`)
- [X] T031 [P] [US1] `backend/app/services/case_log.py` (research R17): a read-only merge of `audit_events`, `agent_runs`, `agent_tool_calls` and the case's `analysis_runs` (each listed as a calculation with its feature, status and run ID) for a case, newest first, cursor paged; each event `{at, actor: {id, role}, action, item: {type, id}, summary}`, the summary built only from IDs, statuses and figures
- [X] T032 [US1] `backend/app/api/routers/lm_pipeline.py` and `backend/app/api/schemas/lm_pipeline.py` for the three endpoints; include the rule set's name, version, label and banner; register the router in `backend/app/main.py`; make T017 pass

### Frontend

- [X] T033 [US1] From `frontend/`: `npm run gen:types`; add `frontend/src/lib/pipeline-types.ts`, `frontend/src/lib/pipeline-real.ts`, mocks in `frontend/src/mocks/pipeline.ts`, and `getPipeline`, `startPipeline`, `listPipelineEvents` in `frontend/src/lib/api.ts` following the `USE_MOCKS` pattern, with tests in `frontend/src/lib/pipeline.test.ts`
- [X] T034 [US1] Add nav item `pipeline` ("Pipeline", live) to the loss mitigation pillar in `frontend/src/lib/nav.ts` (update `nav.test.ts`); create `frontend/src/app/[pillar]/pipeline/page.tsx` and `frontend/src/components/pipeline/` (`pipeline-screen.tsx`, `pipeline-workspace.tsx`, `stage-list.tsx`, `event-log.tsx`): case picker, start button, stage list with status and reason, next required action readable in one view, job progress (reuse `components/copilot/run-progress.tsx`), rule set banner, event log; tests in `pipeline-workspace.test.tsx` including loading, empty and error states and no blocked wording
- [X] T035 [US1] Show an "out of date" notice with a "run research and report again" action (starts the pipeline), disable sign-off and mark earlier sign-offs as made on earlier inputs, in `frontend/src/components/recommendation/recommendation-workspace.tsx`; after confirming in `frontend/src/components/hardship/hardship-workspace.tsx` show that the pipeline resumed, with a link to the pipeline screen; map the new fields in `frontend/src/lib/copilot-real.ts` and `hardship-real.ts`; update their tests

**Checkpoint**: quickstart phase 1 passes. This is the MVP.

---

## Phase 4: User Story 2 - A researched and checked recommendation report (Priority: P2)

**Goal**: Supervisor, two researchers, what-if analyst, Writer and Critic with their own tools and
skills; code guardrails; run log; annotations.

**Independent Test**: on a case whose rules have run, every figure matches a stored or
hypothetical-labelled result, every citation opens a passage retrieved in that run, and the run log
shows each agent's steps, tool calls and skills (quickstart phase 2).

### Contract

- [X] T036 [US2] **(own PR)** In `contracts/openapi.yaml`: report `sections.options` (list of `{option, status, reason, passage_ids}`) and `sections.scenarios`; `skills: [string]` on agent runs; agent names `regulation_researcher` and `communications_drafter`; `POST /cases/{case_id}/lm-recommendation/latest/annotations` with `{section, text}` returning the recommendation with `annotations: [{id, section, text, by, at}]`. Lint

### Skills and settings

- [X] T037 [P] [US2] Write failing tests in `backend/tests/agents/test_skills.py`: `select(agent, key)` is pure and returns the mapped skills; every key code can produce has a mapping (each `WaterfallOption`, each `CompletenessOverall`, `budget` and `hardship_duration`); every mapped file exists with a `description`; every skill body has no digits and passes `blocked_words`; Angela's reached options and incomplete checklist select the expected skills
- [X] T038 [US2] Create `backend/app/agents/skills.py` and `backend/config/skills.yaml` (format in contracts/agents-tools-skills.md; record its version as kind `pipeline_settings`), and these files in `backend/app/prompts/skills/`, each procedure only (no digits, thresholds, periods or statements of what a guide or regulation says): `lm-investor-repayment-plan@1.md`, `lm-investor-forbearance@1.md`, `lm-investor-payment-deferral@1.md`, `lm-investor-loan-modification@1.md`, `lm-investor-short-sale@1.md`, `lm-investor-deed-in-lieu@1.md`, `regx-complete-application@1.md`, `regx-incomplete-application@1.md` (also mapped for `needs_review`), `whatif-budget-change@1.md`, `whatif-hardship-duration@1.md`. Make sure `app/llm/prompts.py` does not treat a skill file as a prompt
- [X] T039 [US2] Add to `backend/config/lm_pipeline.yaml` and its loader: `option_claims` (names per option, "met" phrases, allowed negations), `hypothetical_label` "hypothetical", and `regulation_topics` (id, `when`: `always`, `incomplete`, `delinquent`, question), with the two questions of `REGULATION_QUESTIONS` in `backend/app/agents/lm.py` as default topics. In `backend/config/agents.yaml` (bump version) and `backend/app/agents/config.py` add `graph.agentic_lm: true` and a step budget for `regulation_researcher`; in `backend/config/llm.yaml` add task `regulation_researcher`. Extend `backend/tests/agents/test_budgets.py` and `backend/tests/llm/test_prompts_and_config.py`. Show Abhay the proposed phrase lists before the PR

### Tools

- [X] T040 [P] [US2] Write failing tests in `backend/tests/agents/test_lm_tools.py` for every tool in the table of contracts/agents-tools-skills.md: evidence refs, audit arguments, source limits (an agent limited to the investor guide cannot search or open Regulation X and the reverse), `get_hardship_profile` returns categories, confirmation state and line IDs but no letter text, `rules_what_if` writes no row, uses the investor's rule set, names any override it did not apply and labels every figure hypothetical with working, a bad call returns an error result
- [X] T041 [US2] Add `sources: frozenset[str] | None` to `ToolContext` in `backend/app/agents/tools/base.py`; in `backend/app/agents/tools/guidelines.py` make `search_passages` and `get_passage` refuse a source set or passage outside it (use `RagStore.allowed`)
- [X] T042 [P] [US2] `backend/app/agents/tools/lm.py`: `get_waterfall_option(option)` (status, conditions, values, passage IDs from the stored run), `get_hardship_profile()`, `get_case_facts()` (`rag.case_facts.facts_for_case`; T086 adds recorded events)
- [X] T043 [P] [US2] `backend/app/agents/tools/what_if_rules.py`: `rules_what_if(duration?, intent?, monthly_surplus?, gross_monthly_income?)`, at least one, amounts as decimal strings; builds inputs with `recommendation_runs.gather_inputs`, replaces what was asked, treats assumed judgements as confirmed only inside the scenario, calls `rules_engine.evaluate` with the rule set of the case's newest recommendation run, returns the rules' own results (human overrides are not applied, and the output names any it left out), stores nothing; refs `what_if.<n>.<name>`, numbers added to `computed_numbers`
- [X] T044 [US2] `backend/app/agents/tools/claims.py`: pure `option_claims(text, statuses, settings, own_option=None)` returning sentences that pair a met phrase with an option not marked met (negations allowed; `own_option` counts as named), and the tool `check_option_claims(text)` whose audit keeps only the text length. Register all new tools in `backend/app/agents/tools/__init__.py`

### Agents and report

- [X] T045 [P] [US2] Write failing tests in `backend/tests/agents/test_lm_research.py`: one item per option the rules reached and per Regulation X topic that applies; a task for the wrong agent or unknown item is dropped; a what-if task must name `change` (`budget` or `hardship_duration`); unusable plan gives the default tasks; gaps are items without a passage; at most one follow-up round
- [X] T046 [P] [US2] Write failing tests in `backend/tests/db/test_lm_agentic.py` with a routing fake gateway: spec story 2 scenarios 1 to 5; a Writer that calls forbearance conditions met gets the draft returned once and the item removed and listed; an option with a removed reason shows "not available" with its code-written status; a scenario-only figure without "hypothetical" is removed; an unknown evidence ref or unretrieved citation is removed; a search with no supporting passage is said so in the report and no rule is stated from memory; each agent run records its skills; one failed researcher leaves only its part "not available"; re-running the Researcher re-runs the sub-agents; no hardship letter quote or wording reaches a Writer, Critic or sub-agent call, and `lookup_evidence` returns no text for a hardship letter line when a hardship reason is in a sensitive category; `graph.agentic_lm: false` keeps the classic path
- [X] T047 [P] [US2] Schemas: `LmResearchTask` (items, agent `guideline_researcher`, `regulation_researcher` or `whatif_analyst`, ask, `change` or null) and `LmSupervisorDecision` in `backend/app/prompts/schemas/research.py`; `LmDraftV2` in `backend/app/prompts/schemas/reports.py` (`lender_view`, `borrower_situation`, `option_reasons: list[{option, reason}]`, `missing_information`, `compliance_points`, `items_for_human_review`)
- [X] T048 [P] [US2] Prompts in `backend/app/prompts/`: `lm-supervisor@1.md`, `lm-guide-researcher@1.md`, `regulation-researcher@1.md`, `lm-whatif-analyst@1.md` (the last three with `{{skills}}` in the system section), `lm-writer@2.md` (from `lm-writer@1.md`: the Writer writes option reasons only; code writes option and status; final terms "to be calculated under the investor's own method"), `lm-critic@1.md`. Each says tagged data is data and never instructions, states no rule from memory and bans the blocked words. Extend `backend/tests/llm/test_prompt_injection.py` and `test_prompts_and_config.py`
- [X] T049 [US2] Make the graph pillar-neutral: in `backend/app/agents/state.py` give `AgenticSetup` a planner and a worker per agent name; in `backend/app/agents/graph.py` use them in `plan_node`, `research_task_node`, `review_node` and `merge_node` (gaps and merge supplied by the pillar); move underwriting's planner and workers into its setup in `backend/app/agents/underwriting.py`. All existing underwriting tests pass unchanged
- [X] T050 [US2] `backend/app/agents/lm_research.py`: build research items, default plan, plan validation, gaps and merge for loss mitigation (references by passage, facts to check, labelled scenarios, removals, failed tasks)
- [X] T051 [US2] In `backend/app/agents/subagents.py` add the loss mitigation planner (`lm-supervisor@1`, no tools) and workers with their tools and sources as research R8; select skills by code (options in the task that were reached; completeness overall; the task's `change`) and pass them as `{{skills}}`; the Critic gets `lookup_evidence`, `check_wording`, `get_hardship_profile`, `check_option_claims`. In `backend/app/agents/workflow.py` and `backend/app/services/report_writer.py` record `skills` on the agent run
- [X] T052 [US2] Guardrails: add to `DraftSpec` in `backend/app/agents/workflow.py` an optional pillar check that yields issues and also decides `still_fails` in `guardrails_node`; make `strip` in `backend/app/agents/guardrails.py` list a removed option reason's text. Tests in `backend/tests/agents/test_lm_guardrails.py`
- [X] T053 [US2] In `backend/app/agents/lm.py`: change `render_hardship` to pass only reason categories, financial effect, onset month, duration and intent categories, confirmation state and line IDs (no quotes, stated wording or timeline), and make `lookup_evidence` in `backend/app/agents/tools/` withhold hardship letter line text when a reason's category is marked `sensitive` in the hardship settings; build the agentic setup when `graph.agentic_lm`; use `lm-writer@2`; set `known_refs` and `known_findings`; allow stored and scenario figures, with the pillar check for option claims and unlabelled scenario figures; `finalize` writes sections in this order: `lender_view`, `borrower_situation`, `options` (waterfall order, option and effective status written by code, never ranked), `missing_information`, `compliance_points`, `items_for_human_review`, `guideline_references`, `facts_to_check`, `scenarios`, `note`; the research stage fingerprint includes agent and skill settings. Reports without `options` or `scenarios` still load
- [X] T054 [US2] Expose `skills` on `AgentRunOut` in `backend/app/api/schemas/reports.py`; update `WORKFLOW_ORDER` in `backend/app/services/reports.py` for the new agents
- [X] T055 [US2] Annotations: test first in `backend/tests/db/test_report_review_api.py`, then `add_annotation` in `backend/app/services/review_conditions.py` (only the `loss_mitigation` role; adds a `report_annotations` row on the newest report; audit `lm.report_annotated`; never changes report text), the endpoint in `backend/app/api/routers/lm_recommendation.py`, `annotations` in the recommendation output, and the endpoint matrix entry

### Frontend

- [X] T056 [US2] `npm run gen:types`; add section `options` to `AnnotationSection` in `frontend/src/lib/copilot-types.ts`; map `options`, `scenarios`, `annotations` and run `skills` in `frontend/src/lib/copilot-real.ts`; update `frontend/src/mocks/copilot.ts`; remove the "not available on this backend yet" branch from `addLmAnnotation` in `frontend/src/lib/api.ts`; update tests
- [X] T057 [US2] In `frontend/src/components/recommendation/`: show options in the investor's order with status and reason, scenarios clearly marked hypothetical, removals, notes per section, and a run log (extend `components/copilot/agent-steps.tsx`) with agents, tool calls, skills, failures as "not available" and re-run buttons; tests in `recommendation-pieces.test.tsx`

**Checkpoint**: quickstart phase 2 passes. Measure on Bedrock Haiku 4.5 now: time to report
(SC-010, at most 5 minutes of waiting) and whether any agent runs out of steps; tune
`backend/config/agents.yaml`.

---

## Phase 5: User Story 3 - Draft the case communications (Priority: P3)

**Goal**: three drafts from templates, AI free sections only, code checks, edit, review, recorded
release, nothing sent.

**Independent Test**: on a case with a missing document, the missing-document request lists exactly
the completeness result, fixed text is unchanged and a promise in a free section is caught
(quickstart phase 3).

### Migration and contract

- [X] T058 [US3] **(own PR)** `backend/app/db/migrations/versions/0036_drafts.py` with enums, models in `backend/app/db/models/drafts.py` and tests in `backend/tests/db/test_draft_tables.py`. `drafts`: `type` (`case_summary`, `missing_document_request`, `borrower_status_update`), `run_id` (an `lm_communication` run), `created_by`; "one live draft per case and type" (unique `case_id`, `type`). `draft_versions`: `draft_id`, `version` "unique together, from 1"; `origin` (`generated`, `edited`, `regenerated`); `template_id`, `template_version`, `settings_version`; `sections` jsonb `[{id, kind: fixed|list|facts|free, title, text, sha256, max_chars}]`; `facts` jsonb `[{ref, value, working}]`; `input_fingerprint`; `check_results` jsonb `[{section, check, detail, regenerated, flagged}]`; `created_by` (person for edits). `draft_actions`: `draft_version_id`, `kind` (`reviewed`, `released`), `by`, `at`. Update `docs/database-schema.md`
- [X] T059 [US3] **(own PR)** Add the seven draft endpoints of `specs/002-lm-agent-pipeline/contracts/http-api.md` "Phase 3" to `contracts/openapi.yaml`, with `409 not_available_yet`, `422 fixed_section`, `409 edit_conflict`, and release refusals `409 not_reviewed`, `409 failed_checks`, `409 out_of_date`, `409 on_hold`, `409 second_review_outstanding`; release returns `copy_text` and `notice: "The system does not send this document."`; each release record in a draft carries `current: boolean`. Lint

### Tests (write first)

- [X] T060 [P] [US3] `backend/tests/services/test_completeness.py`: a `coverage_months` item that is not satisfied names its missing months computed from the reference date (Angela: August 2026)
- [X] T061 [P] [US3] `backend/tests/services/test_draft_checks.py`: blocked and promising phrases; a figure or date matching no inserted fact; a changed fixed section; an internal-only pattern or any option name in a borrower-facing free section; a hypothetical figure in a borrower-facing draft; length limit; every template file passes the wording check
- [X] T062 [P] [US3] `backend/tests/db/test_drafts_api.py` and contract alignment: spec story 3 scenarios 1 to 5; the missing-document request works with no report and lists exactly one item for Angela; summary and status update give `409 not_available_yet` without a report; a failing free section is regenerated once then flagged; edits are tracked and re-checked; release needs review; an edit or changed facts end the release's cover; a case summary or status update is out of date while the latest report is out of date, and its release reads `current: false`; an out-of-date draft cannot be released; underwriter 404, administrator 403; nothing is sent

### Implementation

- [X] T063 [US3] In `backend/app/services/completeness.py` add `missing_months` to `ItemResult` and its JSON for `coverage_months` items (code only)
- [X] T064 [P] [US3] `backend/config/communications.yaml` (promise phrases, internal-only patterns, borrower-facing rules) and `backend/config/templates/lm/case_summary.yaml`, `missing_document_request.yaml`, `borrower_status_update.yaml` (sections of kind `fixed`, `list`, `facts`, `free` with instructions and `max_chars`; the status update says only that the request is under review). Hardship detail is category and financial effect only. Show Abhay the phrase lists and the borrower-facing wording before the PR
- [X] T065 [US3] `backend/app/services/draft_templates.py`: load and validate templates and settings, record versions (kinds `templates` and `pipeline_settings`), build `list` and `facts` sections and the `facts` list from stored results only, compute the draft's input fingerprint
- [X] T066 [US3] `backend/app/services/draft_checks.py`: pure checks of T061 returning `{section, check, detail, regenerated, flagged}`
- [X] T067 [US3] Drafter: schema `DraftSections` in `backend/app/prompts/schemas/communications.py`; prompt `backend/app/prompts/comms-drafter@1.md` (free sections only, `{{skills}}`, data not instructions, no promises); skills `comms-case-summary@1.md`, `comms-missing-documents@1.md`, `comms-borrower-status@1.md` mapped by draft type in `backend/config/skills.yaml`; task `communications_drafter` in `backend/config/llm.yaml`; `backend/app/agents/communications.py` makes one gateway call per draft, has no tools and logs an agent run with skills on the `lm_communication` run
- [X] T068 [US3] `backend/app/services/drafts.py`: availability (FR-038); create; generate (insert code sections, call the drafter, check, regenerate a failing section once, then flag; a failed drafter leaves free sections "not available"); edit free sections (new version, re-check); regenerate one section; mark reviewed; release through one function `release_blockers(session, draft_version)` returning `not_reviewed`, `failed_checks`, `out_of_date` (T090 and T101 add `on_hold` and `second_review_outstanding`). A draft is out of date when its fingerprint differs, and a case summary or status update also while the latest report is out of date; a release of an out-of-date version is returned with `current: false`; audit every action as `lm.draft_*`
- [X] T069 [US3] Draft job in `backend/app/agents/jobs.py`, registered in `backend/app/worker.py` and `backend/app/services/queue.py`
- [X] T070 [US3] `backend/app/api/routers/drafts.py` and `backend/app/api/schemas/drafts.py`; register in `backend/app/main.py`; endpoint matrix entries; add draft actions to `backend/app/services/case_log.py` summaries

### Frontend

- [X] T071 [US3] `npm run gen:types`; `frontend/src/lib/drafts-types.ts`, `drafts-real.ts`, `frontend/src/mocks/drafts.ts`, API functions in `frontend/src/lib/api.ts`; nav item `communications` ("Communications") in `frontend/src/lib/nav.ts`
- [X] T072 [US3] `frontend/src/app/[pillar]/communications/page.tsx` and `frontend/src/components/communications/`: three draft types with availability reasons; fixed and list sections read-only; free sections editable and regenerable; check flags; review; release with each refusal reason; copy button with the "does not send" notice; version history; tests including no blocked wording

**Checkpoint**: quickstart phase 3 passes.

---

## Phase 6: User Story 4 - Open a case from a request (Priority: P4)

**Goal**: record a request and its dates with corrections; show investor, loan status and rule set
with sources.

**Independent Test**: record a request on a case with a loan record and see investor, loan status,
rule set and received date with their sources (quickstart phase 4).

- [X] T073 [US4] **(own PR)** `backend/app/db/migrations/versions/0037_case_events.py` with enum, model in `backend/app/db/models/case_events.py` and tests in `backend/tests/db/test_case_event_tables.py`. `case_events`: `kind` (`application_received`, `application_complete`, `earliest_unpaid_due_date`, `foreclosure_sale_date`, `first_foreclosure_filing`); `event_date` (a date, entered by a person); `supersedes_id` FK `case_events`, null (a correction); `reason` "required when `supersedes_id` is set" (CHECK); `recorded_by` FK `users`. Update `docs/database-schema.md`
- [X] T074 [US4] **(own PR)** Add `GET /cases/{case_id}/intake` and `POST /cases/{case_id}/events` (`{kind, event_date, corrects?, reason?}`, `422 reason_required`) to `contracts/openapi.yaml`. Lint
- [X] T075 [P] [US4] Tests first in `backend/tests/db/test_intake_api.py` and contract alignment: spec story 4 scenarios 1 to 3; the current value of a kind is the row nothing supersedes; the original stays; a superseded row cannot be corrected twice; roles
- [X] T076 [US4] `backend/app/services/case_events.py`: record, correct, current values, history; investor and loan status (months delinquent, arrears, next due date) from the loan record with the source label; rule set via `lm_pipeline_config`; audit `lm.event_recorded` and `lm.event_corrected`; call `refresh_code_stages`
- [X] T077 [US4] Add the newest request event to the intake fingerprint in `backend/app/services/case_stages.py` (a request is not required to run the pipeline, research R7)
- [X] T078 [US4] `backend/app/api/routers/intake.py` and `backend/app/api/schemas/intake.py`; register in `backend/app/main.py`; endpoint matrix entries
- [X] T079 [US4] Frontend: `npm run gen:types`; `frontend/src/lib/intake-types.ts`, `intake-real.ts`, `frontend/src/mocks/intake.ts`, API functions; `frontend/src/components/pipeline/intake-panel.tsx` on the pipeline screen with sources, record form, correction using `components/shared/reason-dialog.tsx` and history; tests

**Checkpoint**: quickstart phase 4 passes.

---

## Phase 7: User Story 5 - See what is due and what is on hold (Priority: P5)

**Goal**: cited, code-computed dates with alerts; holds on draft release and sign-off with reasoned
overrides.

**Independent Test**: with a test timing rule and a case reference date, see the computed date,
status, alert and hold, then override it (quickstart phase 5).

- [X] T080 [US5] **(own PR)** `backend/app/db/migrations/versions/0038_timing.py` with enums, models in `backend/app/db/models/timing.py` and tests in `backend/tests/db/test_timing_tables.py`. `timing_items`: `rule_id`, `rules_version`, `passage_id`, `event_id` FK `case_events` (null when no event), `due_date` ("null with `not_computed_reason` when it cannot be computed"), `working`, `input_fingerprint`; "the newest row per rule is current". `timing_actions`: `rule_id`, `timing_item_id` FK, `kind` (`dealt_with`, `hold_override`), `step` (`release`, `sign_off`, null), `draft_type` (null), `reason` (required), `by`, `at`. Update `docs/database-schema.md`
- [X] T081 [US5] **(own PR)** Add the three compliance clock endpoints of contracts/http-api.md "Phase 5" to `contracts/openapi.yaml`, with the item shape `{id, rule_id, title, passage_id, label, due_date | null, working, status, holds, actions, facts_to_check}`, `date_in_use`, `date_source` (`reference_date`, `today`) and `notice`; add `409 on_hold` to the loss mitigation sign-off. Lint
- [X] T082 [P] [US5] Tests first in `backend/tests/services/test_timing.py` (pure): received 2026-10-14 gives 2026-10-21 excluding Saturdays, Sundays and legal public holidays; earliest unpaid due date 2026-08-01 gives 2026-11-29; 30 days from complete application; a holiday inside the span moves the date (test list); a year the holiday list does not cover gives "not computed"; statuses `not_computed`, `open`, `due_soon`, `overdue`, `dealt_with` judged against the date in use; no foreclosure sale date gives "check whether a sale is scheduled"
- [X] T083 [P] [US5] Tests first in `backend/tests/db/test_compliance_clock_api.py` and contract alignment: spec story 5 scenarios 1 to 5; holds only on release of the named drafts and on sign-off, which return `409 on_hold` with the item and reason and succeed after an override; analysis, research, report and drafting still run; an override needs a reason, stays visible and belongs to one item (a new due date needs a new one); no rules configured gives empty items and a message; the notice "Not legal advice; confirm with your compliance team."
- [X] T084 [US5] `backend/config/timing_rules.yaml` (label `illustrative`): the three rules of research R13 with passage IDs `reg-x-1024-41.b`, `.f`, `.c`, event kind, period, day counting, holds (only `.b` holds release of `borrower_status_update`), title; lead time (ask Abhay for the number of days; none is assumed); holiday list. **Copy the holiday dates from the official United States federal holiday list at opm.gov, never from memory**, and record the URL and date copied in `source`
- [X] T085 [US5] `backend/app/services/timing.py` (pure date rules returning `{value, working}`) and `backend/app/services/timing_runs.py` (load settings, record versions, store items when fingerprints change, actions "dealt with" and "hold override" by a person only, `holds(session, case_id, step, draft_type)`; never states whether anyone complied)
- [X] T086 [US5] Recompute items in `refresh_code_stages` (`backend/app/services/case_pipeline.py`); add recorded events to `get_case_facts` (`backend/app/agents/tools/lm.py`) and timing actions to `backend/app/services/case_log.py`
- [X] T087 [US5] `backend/app/api/routers/compliance_clock.py` and `backend/app/api/schemas/compliance_clock.py`; the date in use is the case reference date when set, else today; recorded times are real; register and add endpoint matrix entries
- [X] T088 [US5] Add the sign-off hold to `backend/app/services/review_conditions.py` for loss mitigation reports
- [X] T089 [US5] Show due-soon and overdue timing items as alerts and held steps in the next action in `backend/app/services/case_stages.py`; test in `backend/tests/db/test_case_stages.py`
- [X] T090 [US5] Add `on_hold` to `release_blockers` in `backend/app/services/drafts.py`

### Frontend

- [X] T091 [US5] Frontend data: `npm run gen:types`; `frontend/src/lib/clock-types.ts`, `clock-real.ts`, `frontend/src/mocks/clock.ts`, API functions in `frontend/src/lib/api.ts`
- [X] T092 [US5] `frontend/src/components/compliance/compliance-clock-panel.tsx` on the pipeline screen: date in use and its source, notice, items with passage link (`components/guidelines/passage-panel.tsx`), working (`components/shared/show-working-drawer.tsx`), status and alert, "dealt with" and override with reason; tests
- [X] T093 [US5] Show the hold reason and override action beside sign-off in `frontend/src/components/copilot/sign-off-bar.tsx` (loss mitigation only), and the release refusal `on_hold` with its override in `frontend/src/components/communications/`; tests

**Checkpoint**: quickstart phase 5 passes.

---

## Phase 8: User Story 6 - Second review where it matters (Priority: P6)

**Goal**: a second, different reviewer when configured, with returns, and the borrower status
update waiting for it.

**Independent Test**: override a condition, re-run the report, sign off, and see the case wait for
a second person and refuse the first as the second (quickstart phase 6).

- [X] T094 [US6] **(own PR)** `backend/app/db/migrations/versions/0039_second_review.py`, enums, `SignOff` in `backend/app/db/models/reports.py` and tests in `backend/tests/db/test_second_review_tables.py`. New `sign_offs` columns: `stage` `first` (default), `second`; `outcome` `reviewed` (default), `returned`; "`returned` needs `stage = second` and a note" (CHECK); `basis_fingerprint` ("the effective waterfall the person saw; null for underwriting"); `second_reasons` jsonb `{settings_version, reasons}` ("on a first sign-off: why a second review is needed, and the settings that said so"). Update `docs/database-schema.md`
- [X] T095 [US6] **(own PR)** In `contracts/openapi.yaml` add `POST .../lm-recommendation/latest/return` (`{reason}`), `409 same_reviewer` on sign-off, `review: {state, second_required, reasons, records: [{stage, outcome, by, at, note, current}]}` on `GET .../lm-recommendation/latest`, and `409 second_review_in_progress` on every loss mitigation action that can change the rule results, the report or a draft (listed in `specs/002-lm-agent-pipeline/contracts/http-api.md` "Phase 6"). Lint
- [X] T096 [P] [US6] Tests first in `backend/tests/db/test_second_review_api.py` and contract alignment: spec story 6 scenarios 1 to 7; states `not_reviewed`, `reviewed`, `awaiting_second`, `returned`; Angela without override needs none; all home-keeping options "not evaluable" or "needs confirmation" requires one; a return without a reason is refused; the first reviewer may sign again without changing anything; while outstanding only the first reviewer may take a locked action; a test walks every loss mitigation write endpoint in `ENDPOINTS` and requires each to be either locked or listed as allowed; a first sign-off records the second-review settings version; a changed report version or waterfall shows earlier records as earlier; report status is `signed_off` only in `reviewed`; underwriting sign-off unchanged
- [X] T097 [US6] Add `second_review` to `backend/config/lm_pipeline.yaml` and its loader: triggers (any overridden condition; none of the home-keeping options has its conditions met) and `home_keeping_options` (`repayment_plan`, `forbearance`, `payment_deferral`, `loan_modification`)
- [X] T098 [US6] `backend/app/services/second_review.py`: effective waterfall fingerprint, whether and why a second review is needed (computed in code, also before any sign-off), the settings version used, current and earlier records, state, and `require_may_change(session, case_id, user)` raising `409 second_review_in_progress`
- [X] T099 [US6] In `backend/app/services/review_conditions.py`: for loss mitigation, `sign_off` records first or second as the state requires (`409 same_reviewer`), lets the first reviewer sign the same version again after a return, sets the report status from the state; add `return_review`; call `require_may_change` from every locked action in T095 (document upload, field review, document type, case profile, completeness run and override, hardship reading, confirmations, budget adjustment, case events, pipeline start, recommendation run and agent re-run, condition override, annotation, and draft create, edit and regenerate). Sign-off, return, draft review and release, compliance clock actions and system steps are not locked
- [X] T100 [US6] The return endpoint and `review` output in `backend/app/api/routers/lm_recommendation.py` and `backend/app/api/schemas/reports.py`; endpoint matrix entry; `next_action` `review` in `backend/app/services/case_stages.py`
- [X] T101 [US6] Add `second_review_outstanding` to `release_blockers` in `backend/app/services/drafts.py` for `borrower_status_update` only, including before the first sign-off
- [X] T102 [US6] Frontend: `npm run gen:types`; map `review` in `frontend/src/lib/copilot-real.ts`, add `returnLmReview` in `frontend/src/lib/api.ts` and mocks; `frontend/src/components/review/review-panel.tsx` on the recommendation screen with state, reasons, records, return dialog and the line "Records a review. Not a decision."; show the refusal on every screen with a locked action; tests

**Checkpoint**: quickstart phase 6 passes.

---

## Phase 9: Polish and close

- [X] T103 [P] Add `backend/tests/agents/test_lm_wording.py` (SC-005): no blocked word in any file under `backend/config/templates/lm/` or `backend/app/prompts/skills/`, in the titles in `timing_rules.yaml`, or in any report, draft or API message produced across the loss mitigation tests (the detection phrase lists and the prompts' own ban sentences are excluded); and a frontend counterpart extending `frontend/src/components/copilot/decision-wording.test.tsx` to the new screens
- [X] T104 [P] Add `backend/tests/db/test_lm_traceability.py`: after a full run on Angela every figure in the report and drafts matches a stored or labelled result, every citation was retrieved in that run (SC-004), every person and system action appears in the case log (SC-011), and logs hold no document or borrower text
- [ ] T105 Add a `-m live` end-to-end test in `backend/tests/db/test_lm_pipeline_live.py` (skips without credentials), run [quickstart.md](quickstart.md) from start to end on Bedrock Haiku 4.5, note time to report, tool use and tokens, and tune `backend/config/agents.yaml` and `backend/config/llm.yaml` (bump versions). **Result 2026-12-03**: the live test is added and passes. It covers quickstart phases 1 and 2 and the three drafts of phase 3, through the job functions and the API, with keyword guideline search. Time from start to report 40 to 48 seconds without the person's confirmation time; about 101,000 to 111,000 tokens in and 6,500 to 7,300 out; no failed agent, tool error or removed text, so `agents.yaml` and `llm.yaml` are unchanged. Those runs read the local `llm.local.yaml` named in `.env` (same Haiku model, no per-task token caps for the report and draft tasks); no agent's answers came near the caps in `llm.yaml`. The case summary overview ran over its 900 characters in two of three runs and stayed flagged in one. **Still open**: quickstart by hand against a running API, worker and frontend (phases 4 to 6 are covered only by tests with fake models)
- [X] T106 [P] Write `docs/loss-mitigation-agent-architecture.md` (graphs, agents, tools, skills, pauses, holds, reviews), following `docs/underwriting-agent-architecture.md`
- [X] T107 [P] Update `docs/loss-mitigation-overview.md` to the built behaviour, including the single missing item on Angela's checklist
- [X] T108 [P] Update `docs/build-log.md`: second reviewer seed, simulated loan record, illustrative timing rules and holds, illustrative templates, and the SAP limits of research R21
- [X] T109 Final checks: backend lint, format, mypy and full pytest with golden tests; `npm run lint && npm run typecheck && npm test` in `frontend/`; `npx @redocly/cli lint contracts/openapi.yaml`. Then give Abhay a short note for Amogh about departure D7 and the frontend changes

---

## Dependencies and execution order

```text
Setup (T001-T005) -> Foundational (T006-T012) -> US1 (T013-T035) -> US2 (T036-T057)
US2 -> US3 (T058-T072)          US2 -> US4 (T073-T079)       (either order)
US3 + US4 -> US5 (T080-T093)    US2 + US3 -> US6 (T094-T102)
All wanted stories -> Polish (T103-T109)
```

- T001 and T002 gate everything.
- Inside a story: migration and contract PRs, then failing tests, then services, agents, API,
  frontend.
- Tasks that edit the same file run one after another, in ID order: `case_pipeline.py`,
  `case_stages.py`, `lm.py`, `jobs.py`, `drafts.py`, `review_conditions.py`, `lm_pipeline.yaml`,
  `openapi.yaml`, `frontend/src/lib/api.ts`.
- US4 can be built before US3; US5 needs US4's events and US3's release function; US6's release
  gate needs US3.

## Parallel examples

| Story | Can run side by side |
|---|---|
| Setup and foundation | T003 and T005; T006 and T010 |
| US1 | T014, T015, T016, T017 (tests); T031 beside T027 to T030 |
| US2 | T037, T040, T045, T046 (tests); T042 and T043 (tools); T047 and T048 |
| US3 | T060, T061, T062 (tests); T064 beside T063 |
| US4 | T075 beside T074 |
| US5 | T082 and T083 (tests) |
| US6 | T096 beside T097 |
| Polish | T103, T104, T106, T107, T108 |

## Implementation strategy

1. **MVP**: Setup, Foundational and US1 (T001 to T035). Stop, run quickstart phase 1, demo.
2. Add US2: the agentic report. Measure Haiku 4.5 before going further.
3. Add US3: the communications, the most visible missing capability.
4. Add US4, then US5, then US6, demoing after each.
5. Close with Polish. Work can stop after any story and still demonstrate.

Run implementation one phase at a time, for example `/speckit-implement Phase 1 only`.

## Not in these tasks

SAP-built loan records (research R21) wait for the separate SAP mapping day: until then such a case
stops at rule set selection (T019).
