# Database schema

The copilot has 82 tables of its own in PostgreSQL (migrations 0001 to 0045), plus 30 tables of the SAP replica in the `sap` schema. The first 35 were designed up front (sections 1 to 5); the SAP replica, the common mortgage layer, the agent, pipeline and communication tables, the Lending Copilot (applications, personal loan underwriting, staff chat) and the Policy Lab were added after. They arrive migration by migration on the day each feature needs them (see *Migrations by day*). Abhay owns all of them and writes every migration; Arindam has left, so Abhay and Amogh share what he owned (the shape of `agent_runs`, `reports` and the guideline search tables). Settings stay in versioned YAML files in `backend/config`, and the database records which version each run used.

| Section | Tables |
|---|---|
| 1 to 5 | Identity and settings, cases and documents, analysis results, rules, agents and reports, guideline search |
| 6 | The SAP replica (30 tables, `sap` schema) |
| 7 | The common mortgage layer (tenants, parties, loans and their links) |
| 8 | The Lending Copilot: applications, verification, policy evaluations, outcomes, hardship matching |
| 9 | The staff chat |
| 10 | The Policy Lab |

## Conventions for every table

- Primary keys are UUIDs; every row has `created_at`, and rows people change have `created_by` or `updated_by`.
- Money is `NUMERIC(14,2)` and ratios `NUMERIC(9,6)`; never floats. One exception: `calculations.value` is `NUMERIC(20,6)`, because one column holds money, ratios and counts and must not round early; its `unit` says which, and screens round for display.
- Every table with a money column also has `currency_code` (ISO 4217, three capital letters, default `USD`; `loan_financial_snapshots` has no default because a snapshot must say), checked by `tests/db/test_currency_codes.py`.
- A status, type, kind or role column is either a VARCHAR with a CHECK (`enum_type`) or is listed, with its reason, as a deliberately open vocabulary in `tests/db/test_status_columns.py` (document types, source-system names and the like). A new such column cannot be added without choosing.
- Row-Level Security (migration 0032, extended by every later migration that adds a tenant table): every table with a `tenant_id` except `users` has one forced policy, `tenant_isolation`. It began with 22 tables (`cases`, `parties`, `loans` and 19 case-scoped ones) and now also covers the agent, pipeline, communication, timing, Lending Copilot and Policy Lab tables. A row is visible and writable when no tenant is set for the transaction (jobs, the seed, tests, a user with no tenant), when it belongs to no tenant, or when its tenant is the transaction's. The tenant is the per-transaction setting `app.tenant_id`, set from the login token's `tid` claim at the start of every transaction (`app/db/tenant.py`), so a pooled connection never carries it over. `users.tenant_id` says which tenant a person belongs to. Postgres lets a superuser or `BYPASSRLS` role skip policies, so the API logs at startup whether its role does.
- Every foreign key column is indexed, except the "who did it" columns that point at `users` (`created_by`, `updated_by`, `decided_by` ...): users are never deleted and nobody filters by them. `tests/db/test_foreign_key_indexes.py` enforces it.
- Records that came from a document, a model or another system (`fields`, `transactions`, `income_components`, `obligations`, `credit_scores`, `tradelines`, `credit_inquiries`, `loan_records`) have optional provenance columns: `source_system`, `source_table`, `source_record_key` (jsonb), `verified_at` and `verified_by` (both or neither: a record that a person looked, not a decision), `confidence_score` (0 to 1) and `record_version` (from 1).
- Nothing is overwritten: a correction keeps `original_value`, and every change also writes a row to `audit_events`.
- Every analysis is stored as an `analysis_runs` row; "latest" means the newest run for that case and feature.
- `cases.tenant_id` is a foreign key to `tenants`, and every table with a `case_id` (except the append-only `audit_events`) carries the same `tenant_id`, filled from the case by a trigger when a row is inserted, so Row-Level Security can be written against the row without a join. Tables that reach a case only through a parent (pages, lines, fields, findings ...) are scoped through that parent. The tenant is set when the case is created. The Policy Lab tables (section 10) have no case, so their `tenant_id` defaults to the request's tenant (`current_tenant()`) instead. `chat_*`, `servicing_accounts` and the reference tables have no tenant.
- Files live in S3; tables store only the S3 key.

## 1. Identity, settings, platform

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `users` | Users and roles (staff and, since 0041, borrowers) | id, username (unique; a borrower's is their email address, lower case), name, email, role (underwriter, loss_mitigation, admin, borrower; renamed from lm_specialist in 0040), password_hash, is_active (false: cannot sign in, and a token already issued stops working), tenant_id (not under Row-Level Security; none means the person sees every tenant) | All | Abhay | D1 (0040, 0041) |
| `config_versions` | Which settings version a run used | id, kind (checklist, income_method, thresholds, rule_set, llm, templates, pipeline_settings, credit_policy), name, version, label (illustrative, authoritative), source, content_hash, active | All | Abhay | D4 |
| `jobs` | Background job status for the UI to poll | id, kind, case_id, document_id, status, progress, attempts, error, updated_at | All | Abhay | D1 |
| `llm_calls` | One row per model call, no document text | id, job_id, task, prompt_id, provider, model, tokens_in, tokens_out, latency_ms, retried, success | All | Arindam (written by the gateway) | D2, not built (see open questions) |
| `audit_events` | Append-only record of every upload, AI call, calculation and review action | id, at, actor_id, role, case_id, action, entity_type, entity_id, before (jsonb), after (jsonb), reason | All | Abhay | D1 |

## 2. Cases and documents

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `cases` | One borrower scenario | id, tenant_id, case_ref (LP-0001, LM-0001, PL-0001 for a personal loan), pillar (underwriting, loss_mitigation), title, borrower_names (jsonb), employment_type, reference_date, product (mortgage, personal_loan), market (US, BB), source (staff, borrower), status (open, draft, submitted, checking_documents, with_our_team, more_information_needed, waiting_for_response, outcome_recorded, withdrawn; the status lives here and nowhere else, see `case_status_history`), last_activity_at, created_by | 1 | Abhay | D1 (0042, 0043) |
| `loan_scenarios` | Sample loan entered by hand (Pillar 1) | case_id (PK, FK), purpose, occupancy, property_value, loan_amount, proposed_housing_payment, funds_to_close, created_by, updated_by, updated_at (a new entry replaces it; the old values go in the audit event) | 3 | Abhay | D6 (built, migration 0007) |
| `loan_records` | Simulated servicing record (Pillar 2), or one built from the SAP replica (`source` = `sap_replica`) | id, case_id (FK, one per case), loan_id (the servicer's loan number, text), common_loan_id (FK to `loans`, nullable), investor, unpaid_balance, monthly_payment, principal_interest, escrow, next_due_date, months_delinquent, arrears_amount, source = synthetic | 7, 8 | Abhay | D6 (built, migration 0007) |
| `documents` | One uploaded file | id, case_id, file_name, s3_key (unique), sha256, mime, size_bytes, page_count, declared_type (null: auto-detect), doc_type, doc_type_certainty, doc_type_source (ai, user), borrower, period_start, period_end, status, summary, uploaded_by, supplied_by (staff, borrower, bank), set_aside_at, set_aside_by, set_aside_reason (a wrong file is set aside, never deleted: kept and viewable, left out of every check), replaced_by (the document that replaces it) | 1 | Abhay | D1 (0042) |
| `pages` | One page image | id, document_id, page_no, image_s3_key, width, height, read_by (text_layer, tesseract), printed_page_label | 1 | Abhay | D1 |
| `lines` | Numbered text lines, the anchor for all evidence | id, document_id, page_id, line_ref (p1-L31), text, layout_text (table rows with column bars, 0044), bbox (jsonb), confidence | 1 | Abhay | D1 |
| `extraction_runs` | One run of the reader on a document; its fields belong to the run, and one run per document is active | id, document_id, doc_type, active, prompt_id, provider, model, signals (jsonb), created_at | 1 | Abhay | D3 (built) |
| `fields` | Extracted values with evidence and review state | id, document_id, name, value, normalized_value, original_value, line_refs (text[]), certainty, review_status (pending, confirmed, corrected, rejected), reviewed_by, review_reason | 1 | Abhay | D1 |
| `flags` | Every warning from every feature, in one place | id, case_id, feature, entity_type, entity_id, code, severity, message, evidence (jsonb), status (open, resolved, overridden), resolved_by, reason, document_id, field_id, run_id (the subject as real foreign keys: a document or field flag fills the first two, an analysis check fills `run_id`; a CHECK keeps them in agreement with entity_type) | All | Abhay | D3 |
| `completeness_results` | Checklist result per run | id, run_id, case_id, items (jsonb: item_id, label, status satisfied/needs_review/partial/missing, reason, document_ids, override beside the computed status), overall_status (complete, incomplete, needs_review), updated_by, updated_at | 1 | Abhay | D4 (built) |

## 3. Analysis results

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `analysis_runs` | Parent row for every run of a feature | id, case_id, feature (income, assets, credit, hardship, underwriting, lm_recommendation, completeness, lm_pipeline, lm_communication, personal_loan), status, job_id, config_versions (jsonb), started_at, finished_at | 2 to 8 | Abhay | D4 |
| `analysis_run_config_versions` | The relational form of `analysis_runs.config_versions`: which `config_versions` row a run used, one per kind, with real foreign keys (a version a run used cannot be deleted). A trigger on `analysis_runs` keeps it in step with the JSONB, matching each entry by kind, name, version and hash; an entry with no matching row, such as the agents' settings, is not listed | run_id, config_version_id (together the key), kind | 2 to 8 | Abhay | C4 (migration 0023) |
| `case_stage_records` | What a stage of a loss mitigation case did: its inputs' fingerprint, outcome and output. Rows are only added; the highest `seq` of a stage is current, and out of date is computed from the fingerprint | id, seq, case_id, tenant_id (from the case), pipeline_run_id (null outside a pass), stage (intake, documents, hardship_reading, budget, confirmation, rules, research, report), outcome (done, waiting, blocked, failed), input_fingerprint (SHA-256 of input IDs and versions), output_run_id, detail (jsonb: reason codes and IDs, never document text), created_by (null for the system) | 7, 8 | Abhay | Pipeline (built, migration 0035) |
| `calculations` | Every computed figure with its working ("Show working") | id, run_id, case_id, name, value, unit, formula, inputs (jsonb), working, evidence (jsonb) | 2, 3, 4, 7, 8 | Abhay | D4 |
| `income_components` | Income by borrower, employer and component | id, run_id, borrower, employer, component (base, overtime, bonus, commission), current_period, ytd, monthly, included, exclusion_reason, original_included, original_exclusion_reason (what the system decided, kept when a person changes `included`), review_reason, calculation_id, updated_by, updated_at | 2 | Abhay | D4 (built) |
| `transactions` | Bank statement lines with labels; one row per statement and line, not per run, so a later run never relabels a line a person changed | id, document_id, line_ref, account_last4, posted_on, description, amount (the size, never negative), direction (credit, debit), category (the 14 of Feature Design 3.5), counterparty, category_source (ai, user), original_category (what the system labelled, kept when a person reclassifies), needs_review, payroll_match_field_id, sourced, sourced_note, review_reason, updated_by, updated_at | 3 | Abhay | D6 (built, migration 0007) |
| `obligations` | Recurring debts and whether they count toward DTI | id, run_id, case_id, creditor, kind, monthly_payment, balance, source (bank, credit_report, both), counts_toward_dti, reason, original_counts_toward_dti (what the system decided, kept when a person includes or excludes), review_reason, updated_by, updated_at | 3 | Abhay | D6 (built, migration 0007) |
| `hardship_profiles` | Letter read into reason, onset, duration, intent | id, run_id, case_id, document_id (the letter the line IDs belong to), primary_reason, reasons (the other reasons), onset, duration, intent, timeline, enclosed_documents, each as jsonb with quote, line_refs and verified; source (model, seeded_sample), confirmed_by, confirmed_at (the last confirmation). A specialist's confirmation of reason, onset, duration or intent is stored inside that item's jsonb as `confirmation` ({status, value, original, reason, by, at, label}), beside the reading, so there is no separate table and no migration (D6) | 7 | Abhay (prompt output from Arindam) | D5 (built, migration 0006; the v0.5 demo shows the letter profile) |
| `budget_lines` | Budget by category on stated and observed bases | id, run_id, category (one line per run and category), stated_amount, observed_amount, adjusted_amount, adjustment_reason (required whenever there is an adjusted amount), flagged, updated_by, updated_at | 7 | Abhay | D6 (built, migration 0007) |
| `credit_scores` | Bureau scores from the sample report | id, run_id, case_id, document_id, bureau, score, is_representative, line_refs | 4 (P1) | Abhay | D7 (built, migration 0009) |
| `tradelines` | Accounts on the sample credit report | id, run_id, case_id, document_id, position, creditor, account_type, ownership, opened_on, status, balance, credit_limit, monthly_payment, past_due, late_30, late_60, late_90, last_late_on, remarks, line_refs, utilization_over_review_level, late_in_lookback, derogatory | 4 (P1) | Abhay | D7 (built, migration 0009) |
| `credit_inquiries` | Inquiries and their matched new account | id, run_id, case_id, document_id, position, creditor, inquired_on, in_window, matched_tradeline_id, line_refs | 4 (P1) | Abhay | D7 (built, migration 0009) |

## 4. Rules, agents and reports

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `waterfall_results` | Each loss mitigation option and its status | id, run_id, rule_set_version, order_no, option (repayment_plan, forbearance, payment_deferral, loan_modification, short_sale, deed_in_lieu; one result per run and option), status (after overrides: met, not_met, not_evaluable, not_reached, needs_confirmation), original_status (what the rules alone found, kept beside an override), conditions (jsonb: values used, passage ids, each condition's own status and override), overridden, override_reason, overridden_by, overridden_at (an override needs a reason and a person) | 8 | Abhay | D6 (built, migration 0008) |
| `lender_views` | Option cost against foreclosure | id, run_id (one per run), foreclosure_loss, modification_cost, advantage, settings (jsonb), calculation_ids (uuid[]) | 8 | Abhay | D6 (built, migration 0008) |
| `lender_view_calculations` | The relational form of `lender_views.calculation_ids`: which stored calculations hold a view's figures (and working), in order, with real foreign keys. The array stays until every reader has moved | lender_view_id, calculation_id (together the key), position | 8 | Abhay | C3 (migration 0022) |
| `agent_runs` | One row per agent attempt: the Researcher, Writer or Critic, and (migration 0033) the Supervisor and the Researcher's sub-agents. Under tenant Row-Level Security since 0033 | id, run_id, case_id and tenant_id (filled from the run), agent (researcher, writer, critic, supervisor, guideline_researcher, whatif_analyst; only the first three can be re-run alone), attempt (one row per run, agent and attempt), status (queued, running, succeeded, failed), provider, model, prompt_id, output (jsonb), error, input_tokens, output_tokens (null when not recorded), started_at, finished_at | 6, 8 | Abhay and Amogh (Arindam has left) | D6 (built, migration 0008; 0033) |
| `agent_tool_calls` | The audit trail of tool use by the agents (Feature Design 6.6). Arguments hold IDs and parameters, never document text | id, seq (insertion order), run_id, case_id and tenant_id (filled from the run), agent (as in `agent_runs`), scope (the finding or option), tool, arguments (jsonb), result_summary, evidence_refs (text[]), error, duration_ms, started_at | 6, 8 | Abhay | Agents (built, migration 0033) |
| `agent_checkpoints` | The agent graph's state after a step: its short-term memory, so a stopped run carries on. The thread is the run. Read and written only by `app.agents.checkpoint` | id, run_id, case_id and tenant_id (filled from the run), checkpoint_ns, checkpoint_id (one row per run, namespace and id), parent_checkpoint_id, type, checkpoint (bytes), checkpoint_metadata (jsonb) | 6, 8 | Abhay | Agents (built, migration 0033) |
| `agent_checkpoint_writes` | A write a task made in a step, kept until the step's checkpoint is complete | id, run_id, case_id and tenant_id (filled from the run), checkpoint_ns, checkpoint_id, task_id, task_path, idx (one row per run, namespace, checkpoint, task and idx), channel, type, blob (bytes) | 6, 8 | Abhay | Agents (built, migration 0033) |
| `reports` | Draft underwriting or recommendation report | id, run_id, case_id, kind (underwriting, lm_recommendation, credit_memo), version (from 1; one row per run and version), sections (jsonb), guardrail_results (jsonb), status (draft, in_review, signed_off), source (agents, seeded_sample) | 6, 8 | Arindam (shape), Abhay (migration) | D6 (built, migration 0008) |
| `findings` | Findings in a report, each with evidence | id, report_id, priority (significant, attention, information: review order, never eligibility), title, detail, evidence (jsonb), flag_id | 6 | Abhay | D6 (built, migration 0008) |
| `review_conditions` | Suggested conditions and the reviewer's decision (renamed from `conditions` in migration 0021 so it is never confused with SAP's contractual loan conditions in `sap.vzzko*`; the API still calls them `conditions`) | id, report_id, position, text (as written, never changed), priority, source (agent, user), decision (pending, accepted, edited, rejected), edited_text (required when edited), reason (required when edited or rejected), decided_by, decided_at (required for any decision) | 6 | Abhay | D6 (built, migration 0008) |
| `sign_offs` | Record that a person reviewed a report; never a decision | id, report_id, case_id, report_version (the version reviewed), signed_by, role, signed_at, note, stage (first or second reviewer), outcome (reviewed or returned; a return is the second's and needs a note), basis_fingerprint (the effective waterfall seen; null for underwriting), second_reasons (on a first loss mitigation sign-off: settings version and why a second review is needed) (0039) | 6, 8 | Abhay | D6 (built, migration 0008) |
| `report_annotations` | A person's note beside a recommendation report section; the report text is never edited | id, case_id, tenant_id (from the case), report_id, section (waterfall, lender_view, borrower_situation, options, missing_information, compliance_points, items_for_human_review), text, created_by, created_at | 8 | Abhay | Pipeline (built, migration 0035) |
| `drafts` | A case's one case communication of a type; nothing is sent | id, case_id, tenant_id (from the case), type (case_summary, missing_document_request, borrower_status_update; one row per case and type), run_id (its lm_communication run, which the drafter's agent runs hang from), created_by, created_at | 9 | Abhay | Communications (built, migration 0036) |
| `draft_versions` | Every generation, edit and regeneration of a draft; rows are only added | id, case_id, tenant_id (from the case), draft_id, version (from 1; one row per draft and version), origin (generated, edited, regenerated), template_id, template_version, settings_version, sections (jsonb), facts (jsonb: what the text may repeat), input_fingerprint, check_results (jsonb), created_by (the person, for an edit), created_at | 9 | Abhay | Communications (built, migration 0036) |
| `draft_actions` | A person reviewed a version or recorded its release; neither is a decision | id, case_id, tenant_id (from the case), draft_version_id, kind (reviewed, released), by, at, created_at | 9 | Abhay | Communications (built, migration 0036) |
| `case_events` | A date a person recorded on a case, such as when a request arrived; corrections are new rows | id, case_id, tenant_id (from the case), kind (application_received, application_complete, earliest_unpaid_due_date, foreclosure_sale_date, first_foreclosure_filing), event_date, supersedes_id (the row it corrects; each row is corrected once, and a case has one first row per kind), reason (required for a correction), recorded_by, created_at | 7 | Abhay | Intake (built, migration 0037) |
| `timing_items` | A date code worked out from a configured timing rule; the newest row of a rule is current | id, case_id, tenant_id (from the case), rule_id, rules_version, passage_id, event_id (the recorded date counted from; null when none), due_date, not_computed_reason (set exactly when there is no date), working, input_fingerprint, created_at | 7 | Abhay | Compliance clock (built, migration 0038) |
| `timing_actions` | What a person did about one timing item | id, case_id, tenant_id (from the case), rule_id, timing_item_id, kind (dealt_with, hold_override), step (release, sign_off; an override only), draft_type (a release override only), reason (required), by, at, created_at | 7 | Abhay | Compliance clock (built, migration 0038) |

## 5. Guideline search (RAG)

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `rag_chunks` | The searchable form of each guideline passage, for search by meaning. A cache of the source files, which stay the source of truth: it can be emptied and rebuilt. Reference data: no case, no tenant, no Row-Level Security | id, passage_id, part_no (0 is the whole passage; unique with passage_id), source_id, section, heading, text (what was embedded), content_hash (SHA-256 of text), embedding (vector(1024), no vector index), embedding_model (`<provider>:<model>`), updated_at | 5 | Abhay | Guideline search (built, migration 0034) |
| `guideline_sources` | Not built: sources are the files in `data/sources`, read at startup | none | 5 | | |
| `guideline_questions` | Not built: questions, answers, citations and feedback are in `audit_events` | none | 5 | | |

Keyword search runs in code (BM25 in `app/rag/store.py`), so `rag_chunks` has no full-text column.

## 6. SAP replica (Postgres schema `sap`)

A copy of the SAP FS-CML mortgage tables, replicated from the SAP database held in Supabase by another AI project. They live in their own schema, keep SAP's (lower-cased) table and column names and composite keys, and have no foreign keys between them (SAP joins in the application). Only `app.services.sap_sync` writes to them; the copilot's own tables never replace them. Created from migration 0010; the tables arrive group by group in the migrations after it (see *Migrations by day*). The column lists are the specs in `data/sap/spec/*.spec` (one file per table, transcribed from the SAP FS-CML data model); `backend/scripts/gen_sap_tables.py` turns them into the models and migrations, and `tests/db/test_sap_tables.py` checks the database against them. Types: CHAR, NUMC, CLNT, LANG and CUKY become `varchar(n)` (leading zeros survive), DATS a `date`, TIMS a `time`, CURR and DEC an unconstrained `numeric` (never a float). Every SAP table also has `synced_at` and `source_hash`, which the loader fills.

| Table | Purpose | Key | Migration |
|---|---|---|---|
| `but000` | Business partner general data | client, partner | 0011 |
| `but020` | Partner to address assignment | client, partner, addrnumber | 0011 |
| `adrc` | Addresses | client, addrnumber, date_from, nation | 0011 |
| `but100` | Partner roles | client, partner, rltyp | 0011 |
| `but0bk` | Partner bank details | client, partner, bkvid | 0011 |
| `bp001` | FS-specific partner attributes | client, partner | 0011 |
| `bp1010` | Partner credit standing | client, partner | 0011 |
| `vdarl` | Loan header / contract master (one row per loan contract) | mandt, bukrs, sarchiv, ranl | 0012 |
| `vdgpo` | Partner and role assignment to the loan (borrower, co-borrower, payee) | mandt, snumobj, sobjekt, partnr, roletyp, dtrans | 0012 |
| `vdzv` | Payment details of the loan (house bank, method, mandate) | mandt, bukrs, rfha, ssign, waers, dzverb, sbewart | 0012 |
| `vzzkoko` | Condition header: one version of the offer / contract terms (term, commitment, notice, effective interest) | mandt, bukrs, sanlf, rkey1, dguel_kk, nlfd_ang | 0013 |
| `vzzkopo` | Condition items (interest, repayment, fees) with validity and level | the header key, then skoart, dguel_kp, nstufe (with rkey2, rkey3) | 0013 |
| `vzzkopa` | Alternative condition items (formula / reference-rate variants) | the item key, then sformref, svarname | 0013 |
| `vdbobepp` | Business operation: flow data before it becomes a planned record | rbo | 0014 |
| `vdbepp` | Planned flow records (the interest and repayment schedule) | mandt, bukrs, ranl, dtrans, ttrans, ntrans | 0014 |
| `vdbeki` | Actual flow: posted loan document header | mandt, bukrs, rbelkpfd | 0014 |
| `vdbepi` | Actual flow: posted line items of a loan document | mandt, bukrs, rbelkpfd, rposnr | 0014 |
| `vdausz` | Drawings on a disbursement (payout instructions per payee) | mandt, bukrs, ranl, dtrans, ttrans, ntrans, nverf | 0014 |
| `tzpa` | Product types, client level | mandt, gsart | 0015 |
| `tzpab` | Product types, company-code level | mandt, bukrs, gsart | 0015 |
| `tzc37` | Contract status definitions | mandt, bukrs, gsart, statu | 0015 |
| `tzb0a` | Flow type definitions (posting behaviour) | mandt, rantyp, sbewart | 0015 |
| `t001` | Company codes | mandt, bukrs | 0016 |
| `ska1` | G/L account master (chart of accounts) | mandt, ktopl, saknr | 0016 |
| `skb1` | G/L account master (company code) | mandt, bukrs, saknr | 0016 |
| `t012` | House banks | mandt, bukrs, hbkid | 0016 |
| `t012k` | House bank accounts | mandt, bukrs, hbkid, hktid | 0016 |
| `bkpf` | FI document header | mandt, bukrs, belnr, gjahr | 0016 |
| `bseg` | FI document line items | mandt, bukrs, belnr, gjahr, buzei | 0016 |
| `acdoca` | Universal journal (S/4HANA primary line items) | rclnt, rldnr, rbukrs, gjahr, belnr, docln | 0016 |

That is 30 SAP tables (the data model's README says 29, its catalog lists 30). SAP accounting records are the official books: the copilot reads them and never writes to them.

## 7. Common mortgage layer (shared by SAP and the copilot)

One canonical identity per borrower, loan and case, so SAP and the copilot talk about the same people and loans. Nothing here replaces an SAP or AI table, and the AI side never writes to the SAP replica.

| Table | Purpose | Key columns | Owner | Migration |
|---|---|---|---|---|
| `tenants` | An enterprise customer (a lender). Not an SAP client, company code or source system. | id, name | Abhay | 0017 |
| `parties` | One canonical borrower or business partner (`users` stays separate: application users are not borrowers) | id, tenant_id, party_type (individual, organization, group), first_name, last_name, full_name, date_of_birth, created_by, updated_by, updated_at | Abhay | 0017 |
| `party_identifiers` | Every id a source system gave a party. The same id never maps to two parties; an SAP partner number is only unique inside its client, so the identity includes a `scope` | id, party_id, source_system, source_table, source_record_key (jsonb), identifier_type, scope, identifier_value | Abhay | 0017 |
| `party_addresses` | A party's addresses and where each came from | id, party_id, address_type, address_line_1, address_line_2, city, state, postal_code, country_code, valid_from, valid_to, source_system, source_table, source_record_key | Abhay | 0017 |
| `loans` | The canonical loan identity. SAP's loan and the copilot's `loan_records` both connect to it; neither replaces the other | id, tenant_id, display_ref, updated_at | Abhay | 0018 |
| `loan_parties` | Who is on a loan, in which role, and when. One current primary party per loan; the same party in the same role from the same date is one row | id, loan_id, party_id, relationship_type (borrower, co_borrower, guarantor, payee, other), is_primary, effective_from, effective_to | Abhay | 0018 |
| `loan_source_links` | Ties a canonical loan to one original record. The SAP key is kept whole: client, company code, archiving indicator (`sarchiv`) and loan number. One link per source record | id, loan_id, source_system, source_table, source_record_key (jsonb), sap_client, company_code, sarchiv, sap_loan_number | Abhay | 0018 |
| `loan_financial_snapshots` | Normalised figures for comparison, each with one meaning, a currency, a date and a source. Not a replacement for the SAP records | id, loan_id, financial_type (original_amount, commitment_amount, current_loan_amount, outstanding_principal, scheduled_payment, arrears_amount), amount (`NUMERIC(14,2)`), currency_code, as_of_date, source_system, source_table, source_record_key, verification_status (pending, verified, disputed) | Abhay | 0018 |
| `case_loans` | The loans a case is about. A loan can have many cases over time and a case several loans; one primary loan per case | id, case_id, loan_id, relationship_type (primary, related), effective_from, effective_to | Abhay | 0018 |
| `case_participants` | The people in a case; the same people as `cases.borrower_names`, kept in step by `set_profile` (migration 0020 backfilled existing cases; the JSONB column is still what the API and services read, and is dropped only once every reader has moved) | id, case_id, party_id, participant_role (borrower, co_borrower, guarantor), is_primary, position | Abhay | 0018 |

| `document_source_links` | Ties an uploaded document to the SAP record it concerns | id, document_id, source_system, source_table, source_record_key (jsonb), loan_id, case_id, document_type | Abhay | 0019 |
| `integration_events` | One copy of a record between systems. `event_id` is unique, so a delivery that arrives twice is processed once. Holds keys and counts, never document or borrower text | id, source_system, target_system, entity_type, source_record_key, event_type (insert, update, delete), event_id, payload, processing_status (pending, processing, completed, failed), retry_count, error, processed_at | Abhay | 0019 |
| `reconciliation_results` | Written by `app/services/reconciliation.py` (the comparison is done in code with `Decimal` and stored as `{value, working}`; the tolerance is the cross-document one in `config/thresholds.yaml`). An SAP value against a value the copilot read or calculated. Both stay; neither is overwritten. The difference is stored with its working, and a resolved or rejected one records who reviewed it, when and why (a record that a person looked, not a decision) | id, loan_id, case_id, calculation_id, entity_type, field_name, source_system, source_value, comparison_system, comparison_value, difference_details (jsonb `{value, working}`), evidence, reconciliation_status (pending, matched, mismatch, under_review, resolved, rejected), reviewed_by, reviewed_at, review_reason | Abhay | 0019 |

Links to loans and parties are `ON DELETE RESTRICT`; links from a case are `CASCADE`, like the case's other children.

## 8. Lending Copilot: applications, verification and outcomes (migrations 0042, 0043)

Borrower portal applications and the personal loan review (docs/product-plan.md). Every table here has a `case_id` (cascade delete), takes its `tenant_id` from the case by trigger and has the `tenant_isolation` policy, except `servicing_accounts`. Declared answers, checks, evaluations, notes and outcomes are only added, never overwritten: the newest row of a kind is the current one. The application's status is `cases.status` only. Money is `NUMERIC(14,2)`, rates `NUMERIC(7,4)`, and every table with money has `currency_code`. Every table also has `created_at`.

| Table | Purpose | Key columns | Migration |
|---|---|---|---|
| `applications` | What the borrower asked for. Revised terms are separate records and never change these. One per case | id, case_id (unique), borrower_user_id, product (mortgage, personal_loan), amount, term_months, purpose, currency_code, submitted_at | 0042 |
| `application_versions` | One saved set of the borrower's declared answers; citable as evidence | id, case_id, version (from 1; one row per case and version), answers (jsonb), reason (why staff corrected the answers; empty for the borrower's own saves; added in 0043), created_by | 0042, 0043 |
| `application_consents` | A consent the borrower gave, with the exact wording and its version | id, case_id, consent_key, wording, wording_version, accepted_by | 0042 |
| `information_requests` | A request from staff for more information | id, case_id, message, status (open, closed, cancelled), created_by, closed_by, closed_at | 0042 |
| `borrower_messages` | A message a person wrote and released; the portal shows nothing else from staff | id, case_id, body, released_by | 0042 |
| `case_status_history` | Every change of `cases.status` | id, case_id, from_status, to_status, reason, actor_id (null: the system) | 0042 |
| `verification_checks` | A check a person made, and the evidence they relied on | id, case_id, kind (employer, sanctions_aml, existing_exposure, other_income (0043)), result (clear, issue_found), note, amount (existing exposure), currency_code, recorded_by | 0042, 0043 |
| `policy_evaluations` | One run of a credit policy pack over one set of inputs, stored with the inputs so it can be replayed. Not a Policy Lab table, despite the name | id, case_id, mode (live, what_if, shadow, backtest), pack_version, pack_hash, inputs (jsonb), results (jsonb), figures (jsonb), lane (information_missing, outside_policy, exceptions_to_review, no_exceptions_found), created_by | 0042 |
| `policy_exceptions` | An exception to a policy rule that a person raised, and the review of it | id, case_id, rule_id, reason, compensating_factors, expires_on, status (raised, reviewed, returned), raised_by, reviewed_by, reviewed_at, return_reason | 0042 |
| `loan_term_proposals` | Revised terms sent to a borrower; the borrower's response is not an outcome | id, case_id, amount, term_months, annual_rate, instalment, total_repayable, currency_code, evaluation_id (the evaluation they came from), status (sent, accepted, not_accepted, withdrawn, expired (0043)), inputs_changed, sent_by, responded_at | 0042, 0043 |
| `application_outcomes` | What a person recorded after sign-off (`proceed`, `do_not_proceed` or `refer`); the system never states or suggests one. Rows are only added, so reopening keeps the old one | id, case_id, outcome, reasons, report_id, evaluation_id, proposal_id (both optional), amount, term_months, annual_rate, currency_code, recorded_by | 0042 |
| `file_notes` | Something a person noted on a file: that they looked at a point, that a condition is met, or that a debt is paid off by the loan. The newest note about an item counts | id, case_id, kind (looked_at, condition_met, paid_off), item_key, subject (what was looked at, as it was then), note, applies, monthly_payment, balance, currency_code, recorded_by | 0043 |
| `servicing_accounts` | A synthetic servicer register: the loans a hardship request can be matched to. Reference data: no case, no tenant, no Row-Level Security | id, loan_number (unique), borrower_name, date_of_birth, postal_code, record (jsonb: the loan record figures as strings), currency_code | 0042 |
| `loan_match_requests` | A borrower's hardship request matched to a servicing account; a person confirms the match. One per case | id, case_id (unique), loan_number, date_of_birth, postal_code, account_id (null until matched), status (pending, confirmed), confirmed_by, confirmed_at | 0042, 0043 |

Migration 0043 also added indexes on six foreign keys that 0042 left out (the foreign key index rule, see conventions).

## 9. Staff chat (migration 0042)

Conversations belong to the signed-in person and are not case-scoped: no tenant column, no Row-Level Security. A tool call row stores what was looked up for an answer.

| Table | Purpose | Key columns | Migration |
|---|---|---|---|
| `chat_conversations` | One conversation | id, user_id, title | 0042 |
| `chat_messages` | A message in it | id, conversation_id (cascade), role (user, assistant), content, citations (jsonb) | 0042 |
| `chat_tool_calls` | A lookup made to answer one message | id, message_id (cascade), tool, arguments (jsonb), result (jsonb) | 0042 |

## 10. Policy Lab (migration 0045)

Datasets of past applications, backtests, proposed changes, policy documents and the AI runs that helped. Nothing here touches a case or a live policy check; a proposal never changes the policy by itself. These tables have no case, so `tenant_id` defaults to `current_tenant()` and each has the `tenant_isolation` policy. Money inside JSON is kept as text.

| Table | Purpose | Key columns |
|---|---|---|
| `policy_versions` | A champion policy the lab has seen, kept whole so versions compare after the files change | id, content_hash, version, parameters (jsonb) |
| `policy_datasets` | A set of past applications to test against | id, name, source (synthetic, imported), status (ready, blocked), quality (jsonb), row_count, excluded_count, created_by |
| `policy_dataset_rows` | One past application | id, dataset_id (cascade), reference, application_date, data (jsonb: inputs and what happened), issues (jsonb), excluded |
| `policy_backtests` | One run of the champion and the scenarios over a dataset | id, dataset_id (cascade), champion_hash, scenarios (jsonb), summary (jsonb), groups (jsonb: each row's group under each policy), created_by |
| `policy_proposals` | A change a person may send for review | id, number (from the sequence `policy_proposal_seq`), title, state (draft, submitted, accepted, not_accepted, returned), origin (manual, advisor, document, copilot), changes (jsonb), base_hash, rationale, revises_id (the proposal it revises), backtest_id, reports (jsonb: added to, never replaced), created_by, submitted_by, submitted_at, reviewed_by, reviewed_at, review_note |
| `policy_documents` | An uploaded policy document read into rules | id, file_name, sha256, status (queued, running, done, failed), lines (jsonb), rules (jsonb: reviews are appended to each rule), error, uploaded_by |
| `policy_ai_runs` | Each use of a model in the lab, and what its checks removed. Holds token counts, not prompts | id, use (advisor, report, extraction), status, subject_id (the dataset, proposal or document it was for), model, prompt_id, input_tokens, output_tokens, output (jsonb), failures (jsonb), error, created_by |

Each of these also has `created_at`. Specs: docs/fsd-policy-lab.md and docs/tsd-policy-lab.md.

## 11. Not built

- `llm_calls`, `guideline_sources` and `guideline_questions` (see sections 1 and 5 and the open questions).
- Nothing else is deferred: `drafts` and `draft_versions` (migration 0036) and tenant Row-Level Security (migration 0032) are built.

## Migrations by day

Each migration is its own small PR, merged before any code uses its tables.

| When | Migration | Tables | Depends on |
|---|---|---|---|
| D1 to D4 (built) | 0001 to 0005 | users, cases, documents, pages, lines, extraction_runs, fields, flags, jobs, audit_events; then config_versions, analysis_runs, calculations, income_components, completeness_results | None |
| D5 (built) | 0006 Hardship profile | `hardship_profiles` | 0005 (`analysis_runs`); the v0.5 demo needs it |
| D6 (built) | 0008 Shared agent and rules tables | reports, findings, agent_runs, waterfall_results, lender_views, conditions (now `review_conditions`), sign_offs (the guideline tables planned here were not built; see 0034) | The contract PR (report, finding, condition and agent-run shapes) merged first |
| D6 (built) | 0007 Feature tables | loan_scenarios, loan_records, transactions, obligations, budget_lines | 0005 (`analysis_runs`), 0006 |
| D7 (built, migration 0009) | Credit tables | credit_scores, tradelines, credit_inquiries | Feature 4 kept (no decision to cut was recorded) |
| SAP (built, migration 0010) | `sap` schema | none yet (the empty schema) | 0009 |
| SAP (built, migration 0011) | Business partner | `but000`, `but020`, `adrc`, `but100`, `but0bk`, `bp001`, `bp1010` | 0010 |
| SAP (built, migration 0012) | Loan core | `vdarl`, `vdgpo`, `vdzv` | 0011 |
| SAP (built, migration 0013) | Conditions | `vzzkoko`, `vzzkopo`, `vzzkopa` | 0012 |
| SAP (built, migration 0014) | Flows | `vdbobepp`, `vdbepp`, `vdbeki`, `vdbepi`, `vdausz` | 0013 |
| SAP (built, migration 0015) | Customizing | `tzpa`, `tzpab`, `tzc37`, `tzb0a` | 0014 |
| SAP (built, migration 0016) | Finance | `t001`, `ska1`, `skb1`, `t012`, `t012k`, `bkpf`, `bseg`, `acdoca` | 0015 |
| Common layer (built, migration 0017) | Parties | `tenants`, `parties`, `party_identifiers`, `party_addresses` | 0016 |
| Common layer (built, migration 0018) | Loans and links | `loans`, `loan_parties`, `loan_source_links`, `loan_financial_snapshots`, `case_loans`, `case_participants` | 0017 |
| Common layer (built, migration 0019) | Document links, sync events, reconciliation | `document_source_links`, `integration_events`, `reconciliation_results` | 0018 |
| Agents (built, migration 0033) | Agent graph: sub-agent names and token counts on `agent_runs`, the tool-call log and the graph's checkpoints; `agent_runs` and the new tables under the tenant policy | `agent_tool_calls`, `agent_checkpoints`, `agent_checkpoint_writes` | 0032 |
| Guideline search (built, migration 0034) | Passage vectors for search by meaning | `rag_chunks` | 0033 (the `vector` extension is from 0001) |
| Loss mitigation pipeline (built, migration 0035) | Stage records and report annotations; new names in the `analysis_runs.feature`, agent and `config_versions.kind` checks; `agent_runs.skills` | `case_stage_records`, `report_annotations` | 0034 |
| Case communications (built, migration 0036) | Drafts, their versions and review and release records | `drafts`, `draft_versions`, `draft_actions` | 0035 |
| Intake (built, migration 0037) | Recorded case dates and their corrections | `case_events` | 0036 |
| Compliance clock (built, migration 0038) | Computed timing items and a person's actions on them | `timing_items`, `timing_actions` | 0037 |
| Policy Lab (built, migration 0045) | Past applications, backtests, proposals, policy documents and AI runs; the sequence `policy_proposal_seq` | `policy_versions`, `policy_datasets`, `policy_dataset_rows`, `policy_backtests`, `policy_proposals`, `policy_documents`, `policy_ai_runs` | 0044 |
| Line layout (built, migration 0044) | `lines.layout_text`: table rows keep their columns | no new tables | 0043 |
| Review gaps (built, migration 0043) | Notes a person records on a file; `application_versions.reason`; new statuses `withdrawn` (case), `other_income` (check) and `expired` (proposal); six foreign key indexes | `file_notes` | 0042 |
| Lending Copilot (built, migration 0042) | Borrower portal, personal loan underwriting, hardship matching and the staff chat; `cases` gains `product`, `market`, `source`, `last_activity_at` and new statuses; `documents` gains `uploaded_by`, `supplied_by`, set-aside and `replaced_by`; new values `personal_loan` (feature), `credit_memo` (report), `credit_policy` and `pipeline_settings` (config kinds) | `applications`, `application_versions`, `application_consents`, `information_requests`, `borrower_messages`, `case_status_history`, `verification_checks`, `policy_evaluations`, `policy_exceptions`, `loan_term_proposals`, `application_outcomes`, `servicing_accounts`, `loan_match_requests`, `chat_conversations`, `chat_messages`, `chat_tool_calls` | 0041 |
| User access (built, migration 0041) | The `borrower` role on `users.role` (not on `sign_offs.role`: a borrower never signs off); `users.is_active` | no new tables | 0040 |
| Role rename (built, migration 0040) | `lm_specialist` becomes `loss_mitigation` on `users.role` and `sign_offs.role`. `audit_events.role` is append-only, so earlier rows keep the old text and readers accept both | no new tables | 0039 |
| Second review (built, migration 0039) | `sign_offs` gains `stage`, `outcome`, `basis_fingerprint` and `second_reasons` | no new tables | 0038 |
| D3 (built, migration 0032) | Row-Level Security by tenant; `users.tenant_id` | no new tables | 0031 |
| C8 (built, migration 0031) | Provenance columns on 8 source-derived tables | no new tables | 0030 |
| C10 (built, migration 0030) | `tenant_id` (foreign key, indexed) on 19 case-scoped tables, filled from the case | no new tables | 0029 |
| C11 (built, migration 0029) | `documents.s3_key` is unique (the content hash deliberately is not) | no new tables | 0028 |
| C13 (built, migration 0028) | Table comments on `transactions` and `review_conditions` (not SAP's look-alikes) | no new tables | 0027 |
| C12 (built, migration 0027) | `loan_records.common_loan_id` and the `sap_replica` source | no new tables | 0026 |
| C9 (built, migration 0026) | Indexes on 16 foreign keys that had none | no new tables | 0025 |
| C6 (built, migration 0025) | `currency_code` on the eight tables with money columns | no new tables | 0024 |
| C5 (built, migration 0024) | Subject foreign keys on `flags` | no new tables | 0023 |
| C4 (built, migration 0023) | `analysis_run_config_versions` (backfilled; kept in step by a trigger) | `analysis_run_config_versions` | 0022 |
| C3 (built, migration 0022) | `lender_view_calculations` (backfilled from the array) | `lender_view_calculations` | 0021 |
| C2 (built, migration 0021) | Rename `conditions` to `review_conditions` | no new tables | 0020 |
| C1 (built, migration 0020) | Backfill `parties` and `case_participants` from `cases.borrower_names` | no new tables (data only) | 0019 |

## Open questions

- **`llm_calls`.** Due on D2 but never built: the gateway only writes to the structured log (IDs, task names, token counts, never document text). Either build the table, in a new migration, or drop it and rely on the log. Arindam has left, so Abhay and Amogh decide. (Policy Lab model uses are the exception: `policy_ai_runs` records them, with token counts and no document text.)

## How the PRD master tables map here

The PRDs list master data tables (checklists, income_methods, settings, guideline_sources, rule_sets, rule_options, hardship_categories, checklist_items). All except `guideline_sources` are versioned YAML files in `backend/config`, so they are reviewed in PRs like code; `config_versions` records which version each run used. `guideline_sources` is a table because sources are loaded at runtime.
