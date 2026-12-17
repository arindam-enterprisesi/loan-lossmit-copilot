# Policy lab: Technical Specification (TSD)

**Describes:** the code as built, 9 December 2026. Monitoring was updated to 16 December 2026 (branch `feat/abhay/ai-monitoring`).
**Functional behaviour:** [fsd-policy-lab.md](fsd-policy-lab.md) · **State machine:** [state-machines.md](state-machines.md) §18

## 1. Architecture

```
Next.js  /personal-banking/policy-lab
   │  REST, /api/v1/lending/policy-lab
FastAPI router ── services/policy_lab (pure rules, figures, search; DB operations)
   │                    └── personal_loan.evaluate  (unchanged underwriting engine)
   │                    └── credit_policy pack      (config/credit_policy/*.yaml)
   ├── Postgres  policy_* tables, row security by tenant, audit_events
   ├── Storage   policy-lab/{document_id}.pdf
   └── Redis/arq ── worker: run_policy_lab ── agents/policy_lab ── llm.gateway ── model
```

| Layer | Contents |
|---|---|
| Context | Champion pack, clause texts, lab settings, datasets, uploaded documents |
| Deterministic | `evaluate`, variants, gates, figures, guards, analysis, search, export, text checks |
| Human review | Confirm extracted rules, build challengers, submit, review, apply the export |
| Monitoring | `audit_events`, `policy_ai_runs`, backtest and report history |

There is no code path from a model or from the API to a write in `backend/config`.

## 2. Code map

| Path (under `backend/app`) | Purpose |
|---|---|
| `services/policy_lab/settings.py` | Loads and checks `config/policy_lab.yaml` |
| `services/policy_lab/records.py` | One past application: `Record` with `personal_loan.Inputs` and outcome |
| `services/policy_lab/csv_data.py` | Template, import, row checks, quality report |
| `services/policy_lab/synthetic.py` | Fixed-seed data generator |
| `services/policy_lab/variants.py` | Check changes and build a challenger pack |
| `services/policy_lab/engine.py` | Gates, groups, figures, evidence, guards, movement |
| `services/policy_lab/analysis.py` | Numbered findings and consistency notes |
| `services/policy_lab/optimiser.py` | Candidate search |
| `services/policy_lab/report.py` | Report tables and limitations |
| `services/policy_lab/export.py` | Changed YAML files and diff |
| `services/policy_lab/documents.py` | Policy PDF: lines, comparison, reviews |
| `services/policy_lab/service.py` | Database operations and workflow rules |
| `agents/policy_lab/{jobs,steps,copilot}.py` | Background jobs, AI steps, copilot tools |
| `api/routers/policy_lab.py` | HTTP API |
| `db/models/policy_lab.py`, migration `0045_policy_lab` | Tables |
| `prompts/policy-*.md`, `prompts/schemas/policy_lab.py` | Prompts and output shapes |

Frontend: `frontend/src/lib/policy-lab.ts` (client and types) and
`frontend/src/components/lending/policy-lab/` (`screen`, one file per tab, `copilot-panel`, `shared`).

### 2.1 Reused unchanged or nearly so

| Component | Use |
|---|---|
| `services/personal_loan.evaluate` | All results. Not changed for the lab |
| `services/credit_policy` | `get_pack`, parameters, content hash, clause library |
| `services/ingestion.parse_file` | PDF text layer with lines |
| `llm/gateway`, `llm/checks` | Model calls, quote and number checks |
| `agents/chat` | Tool loop and sentence checks; now takes tools, task, prompt and citation builder as arguments |
| `services/queue`, worker, `services/audit`, auth, storage | As elsewhere |

## 3. Configuration and policy versions

### 3.1 `config/policy_lab.yaml`

Versioned (`2026-12-09.1`), labelled `illustrative`. It classifies policy values and holds lab settings. It never
restates a policy value, so there is no second source of thresholds.

| Block | Settings |
|---|---|
| `classes` | `mandatory`, `exception_based`, `configurable`, `manual_only`, `conditional`, `not_in_lab`. An unlisted key is `not_in_lab` |
| `unused` | Keys no check reads |
| `reprices` | `score_low_from`, `score_standard_from`, `short_tenure_months`, `arrears_days` |
| `search` | Per key: loosening direction, step, number of steps, `tighten_only` |
| `search_pairs`, `suggestions_shown`, `failures_shown` | 6, 5, 3 |
| `guards` | `single_reason_share_max` 0.02, `bad_rate_tolerance` 0, `estimate_coverage_min` 0.80, `effects` (`block` or `warn` per guard) |
| `bounds` | Lowest and highest value a challenger may try, for every changeable key |
| `periods` | `later_months` 12 |
| `risk` | `window_months` 12, `bad_days_past_due` 90, `min_sample` 25, `interval_z` 1.96 |
| `near_miss` | 10% of the limit, 20 score points |
| `data` | 20,000 rows, 6 MB, 5% left out at most, 200 issues kept, outcome word mapping |
| `backtest` | `max_challengers` 5 |
| `bands` | Segment and distribution edges |
| `synthetic` | Seed 20261208, 8,000 rows, 2022-12-01 to 2025-11-30, observed on 2026-12-01 |

The portfolio limits used by two guards come from the policy pack (`portfolio_exception_share_max`,
`portfolio_high_dsr_share_max`), not from this file.

### 3.2 Versions

- The champion is the pack in `config/credit_policy`, identified by `content_hash`.
- `remember_champion` stores each hash the lab sees, with all parameters, in `policy_versions`. History is the
  difference between neighbouring rows.
- A challenger is an in-memory copy with version `base~<8 hex>`. It is never stored as a policy.
- Backtests keep `champion_hash`; proposals keep `base_hash`; reports keep `champion_hash` and a change signature
  (sorted `id=value` pairs). A mismatch marks them out of date.
- Drill-down loads the stored champion by hash, so an old backtest still explains itself after the files change.
- The lab settings version is the **method version**: backtests and reports store it, and a different one marks them
  out of date. Change it whenever the way figures are worked out changes.

## 4. Deterministic engine

All money and ratios are `Decimal`. Each figure is `{value, working, shown}`; `shown` is formatted on the server and
a missing value prints `Not enough evidence`.

### 4.1 Variants (`variants.py`)

`apply_changes(pack, changes, on)` refuses: unknown or repeated ID, mandatory value, `not_in_lab` value, unconfirmed
value, negative number, ratio above 1, non-whole months, days, score or years, a value outside its `bounds` (or with
none set), and any break of the order rules (FSD 7.3). Unchanged values are dropped.

### 4.2 Gates and groups (`engine.py`)

| Gate | Condition |
|---|---|
| `G-IDENTITY` | Identity check found an issue |
| `G-FRAUD` | Fraud check found an issue |
| `G-NOT-RECORDED` | Any of identity, fraud, sanctions/AML, employer, existing borrowing is not recorded |

Gates are computed from the record only, so no challenger changes them. A sanctions issue is handled by the rules
engine. Group precedence: not recorded or cannot check → `cannot_check`; gate or prohibited or outside → `outside`;
`exception`; `review`; `clear`. Within limits is `clear` plus `review`. Each row is evaluated with
`reference_date` equal to its application date. Repayment results are never an input to a rule.

### 4.3 Evidence

- Mature: booked with `months_on_book` ≥ 12. Bad: worst days past due ≥ 90.
- Estimate per row: own outcome if mature; else bad rate of mature loans with the same champion reasons and score
  band, if at least 25; else same reasons; else none. Computed once from champion results and reused for every
  challenger.
- Lending book (`Book`): rows within limits under the policy, plus past loans made outside champion limits.
- **Booked terms:** where `booked_amount` or `booked_term_months` differ from the request, `lent_rows` evaluates the
  booked terms under each policy. "Outside loans", the sample pools and the loan's own estimate use those rows. If a
  policy newly lets the request through as asked, the book counts it `as_asked`: no observed outcome, and the estimate
  comes from loans like the request.
- Observed bad rate needs 25 loans and carries a Wilson interval. Estimated rate needs estimates for at least 80% of
  the added applications.

### 4.4 Guards

| ID | State rule |
|---|---|
| `G-EXCEPTIONS`, `G-ONE-REASON`, `G-HIGH-RATIO` | `within` if value ≤ limit; `existing_breach` if over the limit and ≤ champion value; else `broken`; `not_enough_evidence` if no value |
| `G-MONEY-LEFT` | `broken` if `residual_income_min` or `living_cost_per_member` is below champion |
| `G-BAD-RATE` | `within` if estimated ≤ champion estimated + tolerance; `not_enough_evidence` if either is missing |

`G-HIGH-RATIO` is measured against the champion's exception line. Each guard carries its `effect` from the settings.
`PASSING` is `within` and `existing_breach`. `G-BAD-RATE` gets a `note` when the challenger's rate differs from today's
but lies inside today's observed Wilson interval.

`review_proposal(action="accept")` and `export_proposal` refuse (409 `guard_blocks`) when a `block` guard of the current
report is not passing. A `warn` guard not passing must be listed in `acknowledged` (422 `acknowledge_guards`); the list
goes into the audit event.

### 4.5 Backtest

`Comparison(champion, records)` evaluates the champion once; `challenge(pack)` returns rows and a summary: counts,
rates, requested volume, unsecured exposure, medians, bands, rule distribution, segments (age, employment, residency,
household size, net income), guards, and movement (table, newly within, no longer within, changed, repriced).

**Periods:** `cut_date` is the last application date less `later_months`. `Comparison.part` builds a comparison over a
subset from rows already worked out, so each period has its own evidence without a second evaluation. A challenger's
result holds `periods: {cut, earlier, later, differs}`, or none when the data cannot be split.

Backtests run inside the request, off the event loop (`asyncio.to_thread`). Measured: about 4.5 s for 2,700 rows and
three challengers (8 December). On 9 December, on the 8,000-row synthetic set: about 17 s for three
challengers, and 231 s for the suggestion search (the worker allows 1,800 s a job). Stored: scenarios, summary and each row's group
under each policy.

### 4.6 Analysis (`analysis.py`)

Findings `F-nn`: `reason` (top 6), `only_reason` (5), `near_miss` (4), `together` (3), `past_decision` (2 per
outcome), `judgment`, `lent_outside`, `longer_term`. Consistency notes: unused values, values that change no
within-limits result (`dsr_target_max`, `officer_exposure_max`), order breaks.

### 4.7 Search (`optimiser.py`)

1. For each `search` key, try each step looser (unless `tighten_only`) and stricter.
2. Pair the best 6 loosenings (by net applications added) with the best 6 tightenings (by bad rate), on different keys.
3. Keep those with a positive net. Rank by net, then bad rate, then fewest changes.
4. Return up to 5 that pass every guard and up to 3 that do not, as `C-nn`, with direction, guard states, regional
   flag and `not_accepted_before`.

It is a bounded step search, not a global optimiser. It runs on the earlier period only; the candidates it returns are
then run on the later period (`later`, with the guards that differ). It tries 73 combinations on the demo data.

## 5. Data

### 5.1 CSV columns (34)

`reference, application_date, amount, term_months, purpose, date_of_birth, resident, employment_type,
months_employed, household_size, gross_income, variable_income, other_income, net_income, housing_cost, living_costs,
debt_payments, unsecured_balance, credit_score, worst_days_past_due, politically_exposed, rate_type, identity_check,
fraud_check, sanctions_check, employer_check, existing_borrowing_check, recorded_outcome, booked, booked_amount,
booked_term_months, months_on_book, worst_days_past_due_12m, loss_amount`

Required: `reference, application_date, amount, term_months, date_of_birth, employment_type, household_size,
gross_income, net_income, debt_payments`.

The file is refused when it is not UTF-8, has no header, holds a column that looks personal or is not in the template,
lacks a required column, has no rows, or exceeds the size limits. The bank's own outcome words are mapped to
`proceed`, `do_not_proceed` or `refer` by `data.outcome_words`.

### 5.2 Synthetic generator

Deterministic for a seed. A fixed mix of categories builds applications around the champion's own limits. Repayment
uses a stated probability: a base by score band (about 1.2% to 12%), plus additions for ratio-only and exposure-only
exceptions, past arrears and short employment. Some loans are booked at 60% of the amount asked, with no added risk.
Bad loans are spread by running total within a group so a small group is not all good by chance. Its output goes through the same CSV import as real data.

## 6. Database (migration `0045_policy_lab`)

Every table has `id` (UUID), `created_at`, `tenant_id` (default `current_tenant()`) and forced row-level security.
Numbers for proposals come from sequence `policy_proposal_seq`.

| Table | Columns | Notes |
|---|---|---|
| `policy_versions` | `content_hash, version, parameters` | One row per champion seen |
| `policy_datasets` | `name, source, status, quality, row_count, excluded_count, created_by` | `source`: synthetic, imported. `status`: ready, blocked |
| `policy_dataset_rows` | `dataset_id, reference, application_date, data, issues, excluded` | Cascades with its dataset; money held as text in JSONB |
| `policy_backtests` | `dataset_id, champion_hash, scenarios, summary, groups, created_by` | |
| `policy_proposals` | `number, title, state, origin, changes, base_hash, rationale, revises_id, backtest_id, reports, created_by, submitted_by, submitted_at, reviewed_by, reviewed_at, review_note` | `state`: draft, submitted, accepted, not_accepted, returned. `origin`: manual, advisor, document, copilot. Reports are appended |
| `policy_documents` | `file_name, sha256, status, lines, rules, error, uploaded_by` | Reviews are appended to each rule |
| `policy_ai_runs` | `use, status, subject_id, model, prompt_id, input_tokens, output_tokens, output, failures, error, created_by` | `use`: advisor, report, extraction |

No existing table was changed.

## 7. API

Base path `/api/v1/lending/policy-lab`. Contract: `contracts/openapi.yaml`.

| Method and path | Purpose |
|---|---|
| `GET /policy` | Values, classes, clauses, fixed controls, history, consistency |
| `GET /datasets` | List |
| `GET /datasets/template` | CSV header line |
| `POST /datasets` | Import a CSV (multipart) |
| `POST /datasets/synthetic` | Generate the synthetic set |
| `GET /datasets/{id}` | With quality report |
| `GET /datasets/{id}/analysis` | Champion summary, findings, latest suggestions |
| `POST /datasets/{id}/suggestions` | 202; starts the search job |
| `GET /suggestions/{run_id}` | Job status and result |
| `POST /backtests` | `{dataset_id, scenarios: [{name, changes: [{parameter_id, value}]}]}` |
| `GET /backtests`, `GET /backtests/{id}` | List; full result |
| `GET /backtests/{id}/applications` | `scenario`, `show` (all, changed, newly_within, no_longer_within), `group`, `limit` ≤ 200, `offset` |
| `GET /backtests/{id}/applications/{row_id}` | Both results with figures and working |
| `GET, POST /proposals` | `origin`: manual, advisor, copilot; `revises` for a revision |
| `GET, PUT /proposals/{id}` | Detail with history; edit a draft |
| `POST /proposals/{id}/report` | `{backtest_id}`; adds a report version and starts the narrative job |
| `POST /proposals/{id}/submit` | |
| `POST /proposals/{id}/review` | `{action: accept, do_not_accept or return, note, acknowledged}` |
| `GET /proposals/{id}/export` | Files, diff, notes |
| `GET, POST /documents`, `GET /documents/{id}` | Upload and read |
| `POST /documents/{id}/rules/{rule_id}/review` | `confirm`, `correct`, `reject` |
| `POST /documents/{id}/challenger` | Proposed change from confirmed differences |
| `POST /chat` | `{question ≤ 1000, dataset_id, backtest_id, earlier ≤ 6}`; nothing stored |

Main error codes: `change_refused`, `file_refused`, `scenario_count` (422); `dataset_blocked`, `not_a_draft`,
`no_changes`, `out_of_date`, `different_values`, `report_needed`, `not_submitted`, `not_accepted_yet`,
`conflicting_values`, `nothing_to_change`, `export_failed`, `policy_version_missing`, `guard_blocks` (409); `own_proposal` (403);
`acknowledge_guards`, `note_needed`, `unknown_action`, `not_a_pdf`, `too_many_pages`, `unreadable`, `no_text` (422); `storage_failed` (502);
`queue_unavailable` (503).

## 8. Background jobs

`POST` creates a `policy_ai_runs` row and queues `run_policy_lab` with job ID `policy-lab-{run_id}`. The worker moves
it from queued to running to done or failed. The screen polls every 3 seconds. A finished run is not run again. If the
model is off or fails, the advisor keeps the tested candidates, the report keeps its tables, and document reading is
marked failed.

## 9. AI design

### 9.1 What is an agent here

| Use | Shape | Tools |
|---|---|---|
| Policy reader | One structured call per 4 pages | None |
| Policy advisor | One structured call | None |
| Report writer and critic | Writer → critic → one rewrite if needed | None |
| Policy copilot | Tool-using loop: the model picks look-ups | 8 read-only tools |

Only the copilot chooses its own next step. The other three are fixed steps written as plain async functions. Policy
comparison and the risk and compliance checks named in the brief are code, not agents.

**LangGraph is not used in the lab.** The flows are straight lines with at most one rewrite; the app's existing graphs
are tied to case reviews.

### 9.2 Calls and checks

All calls go through `app.llm.gateway.run`. Provider and model per task are in `config/llm.yaml`, effort `low`. The reader
runs on Claude Sonnet 4.6; the other steps run on the default, Claude Haiku 4.5 (which takes no effort setting).

| Task | Prompt | Max tokens | Output shape | Code checks after |
|---|---|---|---|---|
| `policy_reader` | `policy-reader@2` | 8192 | `PolicyStatements` | Quote on its lines; value in the quote (also as percent, years to months, number words) |
| `policy_advisor` | `policy-advisor@1` | 4096 | `Advice` | Only passing candidate IDs; known finding IDs; sentence checks; at most 3 |
| `policy_writer` | `policy-writer@1` | 4096 | `Narrative` | Each point must cite a known metric ID; sentence checks; at most 4 per list |
| `policy_critic` | `policy-critic@1` | 2048 | `NarrativeReview` | Its problems feed one rewrite |
| `policy_chat` | `policy-chat@1` | 2048 | Tool calls and text | Unmatched figures or IDs: one rewrite, then those sentences are deleted |

Decision wording is removed by the same sentence checks. What was removed is recorded in `policy_ai_runs.failures`.

The reader's `value` is a required string, blank when no number is written: offered null, the model left whole replies
without their numbers. Look-ups list rule IDs as `{"id": ...}` so that the copilot's check lets an answer cite them.

### 9.3 Copilot tools

| Tool | Returns | Arguments |
|---|---|---|
| `get_policy` | Values with ID, meaning, class, rule; v0.9 clauses | — |
| `dataset_summary` | Counts and shares per group, within limits, observed bad rate | — |
| `analysis_findings` | Findings and consistency notes | — |
| `test_change` | Today against given values, or a refusal reason | Up to 6 changes |
| `compare_run` | The selected backtest | — |
| `list_applications` | Up to 15: stopped only by a rule, newly or no longer within | `show`, `rule_id` |
| `explain_application` | One application's result, rules and checks | `reference` |
| `tested_suggestions` | The latest search result for this dataset | — |

Limits: 6 loop steps, 5 tool calls per step. Figures are returned already formatted, so the answer can only quote
them. `test_change` computes in memory; no tool writes. Values it tested come back as a `challenger` citation that the
screen turns into a draft.

### 9.4 Monitoring

Added 16 December 2026. While tracing is on, each job is a trace `work.policy_advisor`, `work.policy_report` or
`work.policy_extraction`, and each copilot answer `work.policy_chat`, carrying the four scores of
`agents/scores.py`: `checks_removed`, `decision_wording`, `unverified_figures`, `agent_failed` (numbers only). For a
job, `agent_failed` is 1 when the job failed or the advice or summary was not available; with the model switched off
nothing was tried, so it is 0. Copilot questions over imported data run inside
`tracing.untraced()`, so they send neither a trace nor a score. Charts and alerts: [monitoring.md](monitoring.md).

## 10. Policy document pipeline

1. Check PDF header and size; hash it; a file already read is returned.
2. Read the text layer with `parse_file`; lines get IDs `p{page}-L{n}`. No OCR.
3. Store the file; queue extraction.
4. The reader returns statements: quote, lines, parameter key or none, value, condition, exception, suggested class,
   certainty. The key list given to it includes each unit.
5. `compare` assigns `matches`, `differs`, `conflicting`, `unclear`, `not_executable`, plus flags and a `missing` list.
6. Reviews are appended; the extracted values stay as read.
7. A proposed change is built from confirmed, changeable values that differ. Mandatory ones are returned as `locked`.

## 11. Security and guardrails

| Control | How |
|---|---|
| Access | `policy.view` on every route, `policy.edit` on writes, `policy.review` on review; `config/auth.yaml` gives all three to `admin` |
| Second person | Reviewer may not be the author or submitter (server check) |
| Locked controls | Refused in `apply_changes`, whatever the source (screen, AI, document, API) |
| Isolation | Own tables only; challengers are copies; no writes to cases, evaluations or `config` |
| Activation | None in the app. Export returns file text; nothing is written to disk |
| Personal data | Personal columns refused on import |
| Prompt injection | Prompts state that document text is data; inputs are cleaned; outputs are checked by code |
| Logs | IDs, task names, error types and token counts only |
| Audit | Datasets, backtests, proposals, reports, reviews, exports, documents and rule reviews write `audit_events` |
| Tenants | Row-level security on all seven tables |

**LangSmith:** when tracing is on in `.env`, full prompts are sent, including policy document text. Advisor and writer
prompts hold totals, not application rows. The copilot can look up single applications, so for any dataset that is not
synthetic it runs inside `tracing.untraced()` and nothing from the question is traced.

## 12. Evaluation and testing

### 12.1 Automated tests

| File | Covers |
|---|---|
| `tests/golden/test_policy_lab.py` | Hand-worked champion results, no-change challenger, 40% to 42%, guard effects and states, booked terms, periods, lab limits, small samples, mandatory checks, live pack untouched |
| `tests/services/test_policy_lab_data.py` | Import refusals, bad rows, generator repeatability and shape |
| `tests/services/test_policy_lab_search.py` | Findings, search keeps guards, units given to the reader, export |
| `tests/db/test_policy_lab_api.py` | Whole journey with a blocked and an acknowledged review, scripted-model checks, permissions, tracing guard |
| `tests/db/test_policy_lab_live.py` (`-m live`) | Scored run of the AI steps with the real model |
| `tests/db/test_endpoint_matrix.py` | Every route |
| `components/lending/policy-lab/policy-lab.test.tsx` | Screens and banned wording |

### 12.2 Backtesting method

- Same records and same engine for champion and challenger; only the values differ.
- Repayment evidence is fixed from champion results.
- Every rate states its working; small samples give no figure.
- The last 12 months are held back from the suggestion search and shown separately.
- Not done: significance testing between policies, or validation of the estimate against real outcomes. These are
  needed before real use.

### 12.3 AI evaluation

Code checks are tested with a scripted model in the normal suite. `tests/db/test_policy_lab_live.py` runs the real model:

| Step | Scored | Asserted |
|---|---|---|
| Reader | Regional values found and correct, quotes found, time, tokens | A hidden instruction in a document yields no value |
| Copilot (20 questions) | Right look-up, right values tested, needed figure, "right numbers, wrong meaning", time, tokens | No decision wording |
| Advisor, writer and critic | Picks, sentences removed, time, tokens; a table for a person to rate | Only passing candidates; no decision wording |

No pass mark is set for quality scores. Latest results: [policy-lab-ai-evaluation.md](policy-lab-ai-evaluation.md).

The weekly CI run (`.github/workflows/ai-eval.yml`, not yet run on GitHub) includes this live test with `pytest -m live`.

## 13. Running and releasing

- Apply migration `0045_policy_lab` (`alembic upgrade head`). The worker must be running for suggestions, report
  summaries and document reading.
- `PIPELINE_LLM=fake` switches the model off; figures still work.
- To apply an exported change: replace the files in `config/credit_policy`, update golden tests that assert old
  values, restart API and worker.

## 14. Technical limits and next steps

| Limit | Possible next step |
|---|---|
| Chat not stored | Add a scope to chat conversations and save both chats separately |
| Backtest and analysis run in the request | Move to the worker if datasets grow far beyond 20,000 rows |
| Analysis is recomputed on each visit | Cache by dataset and champion hash |
| Search takes minutes | Reuse unchanged rule results, or run steps in parallel processes |
| Challenger drafts live in the browser | Save them as draft proposals |
| Text-layer PDFs only; two-column quotes fail | Use the OCR and layout path already in document intelligence |
| Several records in JSONB | Split out if they need querying |
| No release controls for a policy change | Shadow run, watching the applied change after release, revert |
