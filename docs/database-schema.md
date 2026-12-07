# Database schema

The copilot needs 35 tables in PostgreSQL, in five groups (plus two deferred): the 34 first designed, plus `extraction_runs`, added on D3 (two of the guideline search tables turned out not to be needed; see section 5). They are added migration by migration on the day each feature needs them (see *Migrations by day*). Abhay owns all of them and writes every migration; Arindam owns the shape of the guideline search tables, `agent_runs` and `reports`. Settings stay in versioned YAML files in `backend/config`, and the database records which version each run used.

## Conventions for every table

- Primary keys are UUIDs; every row has `created_at`, and rows people change have `created_by` or `updated_by`.
- Money is `NUMERIC(14,2)` and ratios `NUMERIC(9,6)`; never floats. One exception: `calculations.value` is `NUMERIC(20,6)`, because one column holds money, ratios and counts and must not round early; its `unit` says which, and screens round for display.
- Every table with a money column also has `currency_code` (ISO 4217, three capital letters, default `USD`; `loan_financial_snapshots` has no default because a snapshot must say), checked by `tests/db/test_currency_codes.py`.
- A status, type, kind or role column is either a VARCHAR with a CHECK (`enum_type`) or is listed, with its reason, as a deliberately open vocabulary in `tests/db/test_status_columns.py` (document types, source-system names and the like). A new such column cannot be added without choosing.
- Row-Level Security (migration 0032): the 22 tables with a `tenant_id` (`cases`, `parties`, `loans` and the 19 case-scoped tables) have one forced policy, `tenant_isolation`. A row is visible and writable when no tenant is set for the transaction (jobs, the seed, tests, a user with no tenant), when it belongs to no tenant, or when its tenant is the transaction's. The tenant is the per-transaction setting `app.tenant_id`, set from the login token's `tid` claim at the start of every transaction (`app/db/tenant.py`), so a pooled connection never carries it over. `users.tenant_id` says which tenant a person belongs to. Postgres lets a superuser or `BYPASSRLS` role skip policies, so the API logs at startup whether its role does.
- Every foreign key column is indexed, except the "who did it" columns that point at `users` (`created_by`, `updated_by`, `decided_by` ...): users are never deleted and nobody filters by them. `tests/db/test_foreign_key_indexes.py` enforces it.
- Records that came from a document, a model or another system (`fields`, `transactions`, `income_components`, `obligations`, `credit_scores`, `tradelines`, `credit_inquiries`, `loan_records`) have optional provenance columns: `source_system`, `source_table`, `source_record_key` (jsonb), `verified_at` and `verified_by` (both or neither: a record that a person looked, not a decision), `confidence_score` (0 to 1) and `record_version` (from 1).
- Nothing is overwritten: a correction keeps `original_value`, and every change also writes a row to `audit_events`.
- Every analysis is stored as an `analysis_runs` row; "latest" means the newest run for that case and feature.
- `cases.tenant_id` is a foreign key to `tenants`, and every table with a `case_id` (except the append-only `audit_events`) carries the same `tenant_id`, filled from the case by a trigger when a row is inserted, so Row-Level Security can be written against the row without a join. Tables that reach a case only through a parent (pages, lines, fields, findings ...) are scoped through that parent. The tenant is set when the case is created.
- Files live in S3; tables store only the S3 key.

## 1. Identity, settings, platform

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `users` | Demo users and roles | id, name, email, role (code and contract: underwriter, loss_mitigation, admin; wider list here is the original design) | All | Abhay | D1 |
| `config_versions` | Which settings version a run used | id, kind (checklist, income_method, thresholds, rule_set, llm, templates), name, version, label (illustrative, authoritative), source, content_hash, active | All | Abhay | D4 |
| `jobs` | Background job status for the UI to poll | id, kind, case_id, document_id, status, progress, attempts, error, updated_at | All | Abhay | D1 |
| `llm_calls` | One row per model call, no document text | id, job_id, task, prompt_id, provider, model, tokens_in, tokens_out, latency_ms, retried, success | All | Arindam (written by the gateway) | D2, not built (see open questions) |
| `audit_events` | Append-only record of every upload, AI call, calculation and review action | id, at, actor_id, role, case_id, action, entity_type, entity_id, before (jsonb), after (jsonb), reason | All | Abhay | D1 |

## 2. Cases and documents

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `cases` | One borrower scenario | id, tenant_id, case_ref (LP-0001, LM-0001), pillar (loan_processing, loss_mitigation), borrower_names (jsonb), employment_type, reference_date, status, created_by | 1 | Abhay | D1 |
| `loan_scenarios` | Sample loan entered by hand (Pillar 1) | case_id (PK, FK), purpose, occupancy, property_value, loan_amount, proposed_housing_payment, funds_to_close, created_by, updated_by, updated_at (a new entry replaces it; the old values go in the audit event) | 3 | Abhay | D6 (built, migration 0007) |
| `loan_records` | Simulated servicing record (Pillar 2), or one built from the SAP replica (`source` = `sap_replica`) | id, case_id (FK, one per case), loan_id (the servicer's loan number, text), common_loan_id (FK to `loans`, nullable), investor, unpaid_balance, monthly_payment, principal_interest, escrow, next_due_date, months_delinquent, arrears_amount, source = synthetic | 7, 8 | Abhay | D6 (built, migration 0007) |
| `documents` | One uploaded file | id, case_id, s3_key, sha256, mime, size_bytes, page_count, doc_type, doc_type_certainty, doc_type_source (ai, user), borrower, period_start, period_end, status, summary | 1 | Abhay | D1 |
| `pages` | One page image | id, document_id, page_no, image_s3_key, width, height, read_by (text_layer, tesseract), printed_page_label | 1 | Abhay | D1 |
| `lines` | Numbered text lines, the anchor for all evidence | id, document_id, page_id, line_ref (p1-L31), text, layout_text (table rows with column bars, 0044), bbox (jsonb), confidence | 1 | Abhay | D1 |
| `extraction_runs` | One run of the reader on a document; its fields belong to the run, and one run per document is active | id, document_id, doc_type, active, prompt_id, provider, model, signals (jsonb), created_at | 1 | Abhay | D3 (built) |
| `fields` | Extracted values with evidence and review state | id, document_id, name, value, normalized_value, original_value, line_refs (text[]), certainty, review_status (pending, confirmed, corrected, rejected), reviewed_by, review_reason | 1 | Abhay | D1 |
| `flags` | Every warning from every feature, in one place | id, case_id, feature, entity_type, entity_id, code, severity, message, evidence (jsonb), status (open, resolved, overridden), resolved_by, reason, document_id, field_id, run_id (the subject as real foreign keys: a document or field flag fills the first two, an analysis check fills `run_id`; a CHECK keeps them in agreement with entity_type) | All | Abhay | D3 |
| `completeness_results` | Checklist result per run | id, run_id, case_id, items (jsonb: item_id, label, status satisfied/needs_review/partial/missing, reason, document_ids, override beside the computed status), overall_status (complete, incomplete, needs_review), updated_by, updated_at | 1 | Abhay | D4 (built) |

## 3. Analysis results

| Table | Purpose | Key columns | Feature | Owner | Due |
|---|---|---|---|---|---|
| `analysis_runs` | Parent row for every run of a feature | id, case_id, feature (income, assets, credit, hardship, underwriting, lm_recommendation, completeness, lm_pipeline, lm_communication), status, job_id, config_versions (jsonb), started_at, finished_at | 2 to 8 | Abhay | D4 |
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
| `reports` | Draft underwriting or recommendation report | id, run_id, case_id, kind (underwriting, lm_recommendation), version (from 1; one row per run and version), sections (jsonb), guardrail_results (jsonb), status (draft, in_review, signed_off), source (agents, seeded_sample) | 6, 8 | Arindam (shape), Abhay (migration) | D6 (built, migration 0008) |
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

## 8. Deferred to phase 2

- `drafts` and `draft_versions` for Feature 9 letters (template version, sections, check results, approval).
- Nothing from phase 2 is deferred for tenants any more: Row-Level Security is built (migration 0032, see conventions).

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

- **`llm_calls`.** Due on D2 but never built: the gateway only writes to the structured log (IDs, task names, token counts, never document text). Either build the table, in the D6 shared migration, or drop it and rely on the log. Arindam decides.

## How the PRD master tables map here

The PRDs list master data tables (checklists, income_methods, settings, guideline_sources, rule_sets, rule_options, hardship_categories, checklist_items). All except `guideline_sources` are versioned YAML files in `backend/config`, so they are reviewed in PRs like code; `config_versions` records which version each run used. `guideline_sources` is a table because sources are loaded at runtime.
