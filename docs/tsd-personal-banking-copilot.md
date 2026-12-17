# Personal Banking copilot: Technical Specification (TSD)

**Covers:** Personal loan onboarding · Personal loan underwriting (Barbados, BBD)
**Describes:** the code as built, 9 December 2026. The agents folder, monitoring and evaluation were updated to 16 December 2026 (branch `feat/abhay/ai-monitoring`).
**Functional behaviour:** [fsd-personal-banking-copilot.md](fsd-personal-banking-copilot.md)
**Shared foundation:** [tsd-mortgage-copilot.md](tsd-mortgage-copilot.md) sections 3 and 4 (sign-in, tenants, jobs, storage, configuration, audit, the document pipeline). This document repeats only what the personal loan changes.
**Not covered here:** the Policy lab, which reuses this product's rules engine: [tsd-policy-lab.md](tsd-policy-lab.md)
**Related:** [state-machines.md](state-machines.md) · [product-plan.md](product-plan.md) (decisions, Appendices A to C) · [database-schema.md](database-schema.md)

## How to read this document

Sections 1 to 3 give the picture. Section 4 is the heart: the policy pack and the rules engine, which are pure code.
Sections 5 and 6 follow a file from the borrower's first click to the staff outcome. Sections 7 to 14 cover the agents,
chat, data, API, AI, security, testing and running it. The rule that runs through everything: **code decides and
calculates; the model reads, labels and writes; a person decides.**

## 1. Architecture

```
Next.js  /apply (borrower)                          /personal-banking/... (staff)
   │  REST /api/v1  (through /api/proxy, which adds the token)
FastAPI ── routers: borrower · lending · cases · documents · jobs · chat · audit
   │          └── services: portal · intake_checks · pl_inputs · personal_loan (pure) · pl_underwriting · pl_memo
   │                        credit_policy (policy pack) · bureau · lending_views · case_status
   ├── Postgres   applications, application_versions, policy_evaluations, verification_checks, policy_exceptions,
   │              loan_term_proposals, file_notes, application_outcomes, reports, review_conditions, sign_offs ...
   ├── S3         originals and page images
   └── Redis/arq ── worker ── process_documents · run_agents(kind="personal_loan") ── agents/personal_banking ── llm.models (get_model) ── model
```

| Layer | Contents |
|---|---|
| Context | The case, the borrower's answers (versioned), documents and lines, the synthetic bureau record, the policy pack, the policy clauses |
| Deterministic | `personal_loan.evaluate` (rules, sums, grade, rate, lane), the comparisons, document age checks, blockers for sending terms and recording an outcome, every text check |
| Agents | Supervisor, policy researcher, what-if analyst, writer, critic; the chat. Read-only |
| Human review | Recording checks, raising and reviewing exceptions, noting points, marking debts and conditions, sending terms, deciding conditions, signing off, recording the outcome |
| Monitoring | `audit_events`, `policy_evaluations` (inputs stored for replay), `agent_runs`, `agent_tool_calls`, `case_status_history` |

## 2. Code map

### 2.1 Backend (`backend/app`)

| Path | Purpose |
|---|---|
| `services/credit_policy.py` | Loads and checks the three policy files; `PolicyPack`, `get_pack`, `load_clauses`, `library`, `passages_for` |
| `services/personal_loan.py` | **Pure rules engine.** `Inputs`, `evaluate`, `RuleResult`, `Figure`, `Evaluation`, `monthly_instalment`, `debt_service_ratio` |
| `services/pl_inputs.py` | `gather`: builds `Inputs` from answers, documents, bureau and recorded checks; builds the declared-against-documented comparisons |
| `services/bureau.py`; `config/synthetic_bureau.yaml` | The synthetic credit bureau, found by national ID number |
| `services/portal.py`, `intake_checks.py` | Borrower side: sign-up, start, answers, consent, upload checks, submit, answer a request, withdraw, respond to terms |
| `services/pl_underwriting.py` | Staff actions: `refresh`, checks, exceptions, points, debts, corrections, requests, messages, revised terms, sign-off, outcome |
| `services/pl_memo.py` | Writes the credit memo and its conditions; `decide_condition`, `add_condition` |
| `services/case_status.py` | The status machine (`ALLOWED`) |
| `services/lending_views.py` | `staff_file`, `staff_cases`, `borrower_view`, `dashboard` |
| `agents/personal_banking/` (`run.py`, `graph.py`, `supervisor.py`, `tasks.py`, `policy_researcher.py`, `whatif_analyst.py`, `critic.py`, `case.py`) | The underwriting agent graph for personal loans; `case.py` has the dossier, findings, policy store and what-if tool |
| `agents/common/` (`nodes.py`, `state.py`, `invoke.py`, `research.py`, `guardrails.py`, ...), `agents/middleware.py` | Shared with mortgage: the graph's tail, building and running an agent, the code checks, the middleware |
| `agents/chat.py` | Staff chat, including the `loan_policy` look-up |
| `agents/scores.py` | The four numbers the code checks report on each traced memo and chat answer |
| `evaluation/pl_underwriting.py`, `pl_retrieval.py`, `judge.py` | The agent experiment, the policy search comparison and the AI quality judge (section 12) |
| `api/routers/borrower.py`, `lending.py` | The two routers this product uses (plus `cases`, `documents`, `jobs`, `chat`, `audit`) |
| `db/models/lending.py` | Tables for this product (section 10) |
| `prompts/pl-*.md` | Prompts for the personal loan agents |

### 2.2 Frontend (`frontend/src`)

| Path | Purpose |
|---|---|
| `app/apply/`, `components/portal/` (`application-screen`, `portal-home`, `register-form`, `questions.ts`) | The borrower portal. `questions.ts` holds the form fields, debt kinds and purposes; their names are those the backend reads |
| `app/(staff)/personal-banking/` | `page.tsx` (dashboard), `cases/`, `cases/[caseId]`, `[view]` (one part of the file for a chosen case), `policy-lab/` |
| `components/lending/` | `pb-nav.ts` (the menu), `pb-view-screen`, `file-screen`, `file/` (`assessment`, `declared`, `records`, `review`, `underwriting`, `copilot`), `queue-screen`, `dashboard-screen`, `chat-screen`, `staff-sidebar` |
| `lib/lending.ts`, `lib/api-types.ts` | Typed client; types generated from the contract |

A personal loan case opens inside Personal Banking (`casePath` sends `PL-` references to `/personal-banking/cases/{id}`);
a mortgage case opens at `/files/{id}`.

## 3. Shared platform, in brief

| Topic | Rule for the personal loan |
|---|---|
| Sign-in | Same token and database lookup per request. Staff routes need `staff.access`; the review actions use `underwriting.review` (admin holds it); the portal needs `borrower.apply` |
| Product and market | `cases.product = personal_loan`, `cases.market = BB`, currency `BBD`, reference `PL-nnnn`. Lookups **fail closed**: a mortgage list never returns a personal loan case, and `lending._personal` answers 404 for any other product |
| Tenants | Row-level security as in mortgage; every table in section 10 carries `tenant_id` |
| Jobs | `process_documents` (reading) and `run_agents` with `kind="personal_loan"` (the memo). Everything else here is synchronous code inside the request |
| Documents | The same pipeline. Barbados types added: `national_id`, `passport`, `proof_of_address`, `job_letter`. For the Barbados market the reader runs with `day_first=True` and `BDS$`/`BBD` amount marks are understood (`services/normalize.py`, `extraction.py`) |
| Audit | Every action below writes `audit_events` through `pl_underwriting._log` or `audit.record` |

## 4. The policy pack and the rules engine

### 4.1 The policy pack (`services/credit_policy.py`)

Three YAML files in `backend/config/credit_policy`, loaded together as one `PolicyPack` with one `content_hash`:

| File | Version | Content |
|---|---|---|
| `base.yaml` | `2026-12-07.2` | Rules from policy v0.9 (debt service bands, exposure multiple, longest term, variable income cut, stress add-on, portfolio limits) |
| `bb_addendum.yaml` | `2026-12-07.2` | The Barbados values (`BB-02` to `BB-26`) |
| `bb_rates.yaml` | `2026-12-07.1` | The rate sheet (`RS-01` to `RS-06`) |
| `clauses.yaml` | `2026-12-07.1` | Word-for-word v0.9 lines, shown beside the rule that cites them and read by the policy researcher. Never copied into a memo. A test checks every line against the PDF |

Every parameter is a model with `id, key, value (string), unit, basis (policy | public | proposed | open), source, status
(confirmed | unconfirmed), confirmed_by, confirmed_on, effective_from, effective_to`. **A parameter is used only when it is
confirmed, has a value and is in effect on the date asked for** (`PolicyPack.parameter(key, on)`); anything else reads
`None` and every rule that needs it returns `cannot_check`. Each file is `label: illustrative`. `pack.value(key, on)`
returns a `Decimal`. Fees (`RS-06`) are `unconfirmed` with no value, so they are never in the sums.

| Key | Value | ID |
|---|---|---|
| `dsr_low_max`, `dsr_target_max`, `dsr_exception_above`, `dsr_prohibited_above` | 0.30, 0.35, 0.40, 0.45 | `POL-DSR-*` |
| `unsecured_net_multiple` | 6 | `POL-EXPOSURE` |
| `term_max_months`, `term_min_months` | 84, 12 | `POL-TERM-MAX`, `BB-04` |
| `amount_min`, `amount_max` | 1,000, 30,000 | `BB-03-MIN`, `BB-03-MAX` |
| `age_min` | 18 | `BB-02` |
| `variable_income_reduction`, `other_income_reduction` | 0.20, 0.30 | `POL-VARIABLE-CUT`, `BB-10` |
| `stress_add_on`, `country_stress_rate` | 3, 11.05 | `POL-STRESS`, `BB-12` |
| `living_cost_per_member`, `residual_income_min` | 642.52, 300 | `BB-07`, `BB-08` |
| `pensionable_age` | 67 (67.5 from 2028; 68 from 2034, by `effective_from`) | `BB-13*` |
| `short_tenure_months`, `arrears_days`, `arrears_lookback_months` | 12, 60, 24 | `BB-15`, `BB-18-*` |
| `score_low_from`, `score_standard_from`, `score_elevated_from`, `score_min`, `score_max` | 720, 660, 600, 300, 850 | `BB-17-*`, `BB-16-*` |
| `officer_exposure_max`, `senior_exposure_max` | 20,000, 50,000 | `BB-19`, `BB-20` |
| `revised_terms_days` | 14 | `BB-22` |
| `payslip_max_age_days`, `address_max_age_days`, `job_letter_max_age_days`, `statement_max_age_days` | 45, 90, 90, 60 | `BB-23` to `BB-26` |
| `rate_low`, `rate_standard`, `rate_elevated` | 7.50, 8.75, 10.50 | `RS-01` to `RS-03` |
| `portfolio_exception_share_max`, `portfolio_high_dsr_share_max` | 0.05, 0.03 | `POL-PORT-*` (dashboard and the policy lab guards) |

Rule: a value may be changed only by editing the file and raising its `version`. Golden tests that assert old values
must then be updated. An accepted policy lab change is exported as replacement files for these (see the policy lab TSD).

### 4.2 `personal_loan.evaluate(pack, inputs) -> Evaluation`

**Pure: no database, no model, no clock.** It serves the first assessment, every revised-terms scenario, every what-if
and every policy lab backtest, so it takes everything as arguments, including `reference_date`.

**Inputs** (`Inputs`, frozen dataclass; `None` means not known): reference date, amount, term, purpose, date of birth,
resident, employment type (`permanent | temporary | probation | self_employed | retired`), months employed, household
size, gross income (verified base pay), variable income, other income, net income, housing cost, declared living costs,
debt payments, unsecured balance, credit score, worst days past due, politically exposed, rate type (`fixed` default),
`missing` (absent required items), `checks` (the recorded `(kind, result)` pairs), `document_dates`, ID expiry,
`passport_undated`, and the settled (paid-off) payments, balance and unsecured amount. `to_json()` makes it storable
(decimals and dates as strings).

**Order of work:**

```
grade ─► rate (rate_<grade>) ─► applicant rules (age, amount, term)
      ─► affordability (instalment, total, gross and net used, debts after paid-off, DSR, stress, residual, exposure)
      ─► history rules (score, arrears, tenure) ─► enhanced review triggers ─► document ages and ID expiry
      ─► recorded-check rules ─► R-MISSING items ─► authority (second review) ─► lane
```

**Arithmetic.** `Decimal` throughout; `CENT = 0.01`; amounts quantised `ROUND_HALF_UP`; ratios to six places
(`SIX_PLACES`). Each figure is a `Figure(name, value, unit, working)`; each rule is a `RuleResult(rule_id, title, status,
detail, clause, value, limit, parameter_ids)`. `monthly_instalment(amount, annual_rate_percent, months)` is the standard
reducing-balance formula, rounded half-up. `debt_service_ratio = (debts + instalment) / gross`.

| Figure name | Working |
|---|---|
| `annual_rate` | `<grade> risk, rate sheet <id>` |
| `instalment`, `total_repayable`, `total_interest` | `amount at rate% over n months`; `instalment x n` ("fees and stamp duty not included"); `total − amount` |
| `gross_income_used` | `gross + variable × (1 − variable_cut) + other × (1 − other_cut)`, extra quantised |
| `net_income_used` | `net + the same extra` |
| `debt_payments_counted` | `debts − settled payments`, floored at zero |
| `debt_service_ratio` | `(debts + instalment) / gross used` |
| `stressed_ratio` | Same at `max(rate + add_on, country_stress_rate)`; variable-rate only |
| `living_costs_used` | `max(declared, per_member × household)` |
| `residual_income` | `net used − debts − instalment − housing − living used` |
| `unsecured_exposure` | `unsecured (less settled) + amount` |

**Grade** (`_grade`): the worst of (a) score band (`None`, or below `score_standard_from` → elevated; below
`score_low_from` → standard; else low), (b) `worst_days_past_due ≥ arrears_days` → elevated, (c) temporary or probation, or
months employed below `short_tenure_months` → elevated. Index into `("low", "standard", "elevated")`. The debt ratio is left
out on purpose (it depends on the instalment, which depends on the rate).

**Rule statuses:** `within`, `review`, `exception`, `outside`, `prohibited`, `cannot_check`. `needing_exception` is
`exception` plus `outside`. `prohibited` can never be overridden.

| Rule ID | Status when broken | Notes |
|---|---|---|
| `R-AGE` | prohibited | `age_on(dob, reference_date)` against `age_min` |
| `R-AMOUNT-MIN`, `R-AMOUNT-MAX`, `R-TERM-MIN` | exception | |
| `R-TERM-MAX` | **prohibited** | |
| `R-DSR` | review above target; exception above `dsr_exception_above`; prohibited above `dsr_prohibited_above` | `_dsr_status` |
| `R-STRESS` | same bands | Only for `rate_type == "variable"` |
| `R-RESIDUAL` | outside | Cannot check if net, debts, housing or household size is unknown |
| `R-EXPOSURE` | exception | `exposure ≤ net monthly income × multiple` |
| `R-SETTLE` | review | Settled balance above the amount: all debts count again |
| `R-SCORE` | outside below `score_elevated_from`; review below `score_standard_from` or when no score | |
| `R-ARREARS`, `R-TENURE` | review | |
| `R-PEP`, `R-NON-RESIDENT`, `R-TEMPORARY`, `R-NOT-SALARIED`, `R-CONSOLIDATION`, `R-RETIREMENT` | review | `R-RETIREMENT`: age at the loan's end (reference date plus term) reaches `pensionable_age` |
| `R-DOC-PAYSLIP`, `R-DOC-ADDRESS`, `R-DOC-LETTER`, `R-DOC-STATEMENT` | cannot_check | Age = `reference_date − newest date`; older than the limit, or no readable date |
| `R-ID-EXPIRY` | cannot_check | Expired, or passport with no readable expiry |
| `R-SANCTIONS` | prohibited | A recorded issue |
| `R-EMPLOYER`, `R-EXISTING` | exception | A recorded issue |
| `R-MISSING`, `R-RATE` | cannot_check | Absent items; rate not set |

**Lane.** Any `cannot_check` → `information_missing`; else any `prohibited` or `outside` → `outside_policy`; else any
`exception` or `review` → `exceptions_to_review`; else `no_exceptions_found`.

**Authority.** If `unsecured_exposure > officer_exposure_max`, `second_review_reasons` holds
`above_credit_officer_authority`. `pending_checks` lists the required checks (`employer`, `sanctions_aml`,
`existing_exposure`) not yet recorded.

The test for each rule is in `tests/golden/test_personal_loan_golden.py` (section 12).

## 5. Part A: Onboarding

### 5.1 Components (see the mortgage TSD section 5 for the shared mechanics)

| Piece | Detail |
|---|---|
| Account | `POST /borrower/register`; `users.role = borrower` |
| Start | `portal.start(kind="personal_loan")`: creates a `cases` row (`source=borrower`, `status=draft`, `PL-` reference) and an `applications` row; refuses a second unfinished personal loan application |
| Answers | `application_versions` (`version`, `answers` JSONB, optional `reason`). The borrower's saves have no reason; a staff correction has one. "Latest" is the highest version; nothing is overwritten |
| Required to submit (`REQUIRED["personal_loan"]`) | `full_name, date_of_birth, national_id_number, address, resident, employer_name, employment_type, employment_start_date, household_size, monthly_gross_income, monthly_net_income, housing_cost, politically_exposed`; plus `amount`, `term_months`, `purpose`; plus both consents |
| Optional | `monthly_other_income`, `living_costs`, `debts` (a list of `{kind, balance, monthly_payment}`) |
| Consents | `credit.yaml`-style keys `data_processing`, `credit_bureau` from `portal.yaml`; `application_consents` stores key, wording, wording version, user |
| Documents asked | `portal.yaml` → `products.personal_loan.documents`: identity (`national_id`, `passport`), address, job letter, payslips (`pay_stub`), bank statements |

### 5.2 Upload checks (`intake_checks.assess`)

For a personal loan, each required kind must be present among the documents in use. The checks add, from the policy pack:

| Check | Source of the limit |
|---|---|
| Newest payslip, proof of address, job letter, bank statement not older than the limit on the day of submitting | `payslip_max_age_days` 45, `address_max_age_days` 90, `job_letter_max_age_days` 90, `statement_max_age_days` 60 |
| Identity document not expired | The expiry date read from the ID or passport |

The borrower sees the fixed sentences from `portal.yaml`; staff see the rule results (`R-DOC-*`, `R-ID-EXPIRY`). A
warning does not block submitting (`send_anyway`); a missing, unreadable or still-being-read required file does.
`portal.submit` is the same function as for mortgage (section 5.3 of that document). For a personal loan, `_run_checks`
calls `pl_underwriting.refresh`. When reading ends, `portal.documents_processed` moves `Checking documents → With our
team` and calls `refresh` again.

### 5.3 What the borrower view exposes

`lending_views.borrower_view`: status label, still-needed list, each file's message, released messages, released letters (none
for a personal loan), and, only while a set is `sent`, the revised terms (amount, term, rate, instalment, total
repayable, the last day to answer, and the sentence that acceptance does not mean the loan will go ahead). Never the
lane, rule results, ratios, bureau data or memo.

## 6. Part B: Underwriting

### 6.1 Assembling the inputs (`pl_inputs.gather`)

`gather(session, case) -> FileFacts` returns `Inputs`, the comparisons, the debts list, the sources (evidence per
fact) and the read documents. Documents are the ones **in use** (not set aside).

| Input | Rule in code |
|---|---|
| Gross, variable and net pay | Recent payslips only (within `payslip_max_age_days` of the reference date; all of them if none is, so the age rule can say so). Per slip: `(gross − overtime − bonus) × monthly_factor(pay_frequency)`; variable = `(overtime + bonus) × factor`; net taken in proportion to base share. Averaged (`_average`) over slips |
| Reference date | `case.reference_date` (set at submission) |
| Months employed | From the job letter's start date, else the typed start date; whole months, less one if the day of month has not arrived |
| Other income | Only `min(recorded proof amount, declared)` when the newest `other_income` check is `clear`; else zero |
| Debt payments | `max(declared payments, bureau payments)` |
| Unsecured balance | `max(declared, bureau, recorded existing exposure)`; secured kinds (`SECURED_DEBTS`) are excluded |
| Bureau record | `bureau.lookup(national_id_number)` → score, worst days past due, debts. No record = no score |
| Paid-off debts | Only when `purpose == "debt_consolidation"`: debts with a current `paid_off` file note whose subject, balance and payment still match. Settled payments, balance and unsecured are computed against both the declared and the bureau lists |
| Terms | `current_terms`: the requested amount and term, or the newest accepted revised set |
| Recorded checks | Newest `verification_checks` row per kind |
| Document dates | `DATED`: the first date field present per kind (`pay_date` or `pay_period_end`, `issue_date`, `letter_date`, `statement_period_end`); the newest wins |
| `missing` | Each required document kind with nothing read |

**Comparisons** (`_compare`, each `{key, label, declared, documented, status, evidence}` with status `matches`,
`differs` or `not_available`): name against the ID, date of birth against the ID (exact), address against the proof of
address, employer against the job letter, income typed against payslips (within `income_difference_review` 10% from
`portal.yaml`), debts typed against the bureau, take-home pay against money seen paid into the account (within 10%). Text
matches by `_same_text`: nearly all words equal. Each comparison keeps the line it was read from.

### 6.2 `refresh` and the evaluation record

`pl_underwriting.refresh(session, case)`:

1. `gather`, then `evaluate(get_pack(), inputs)`.
2. Compare the new `inputs + sources + comparisons` with the previous live `policy_evaluations` row and the pack hash.
   **If equal, return the existing row; a new row is stored only when something changed.** This one call serves "on submit",
   "after a correction" and "when someone looks".
3. Otherwise insert a `policy_evaluations` row (`mode=live`, `pack_version`, `pack_hash`, `inputs` (with `sources` and
   `compared`), `results`, `figures`, `lane`).
4. If anything beyond the amount and term changed (`_beyond_terms`), mark open revised terms (`sent` or `accepted`)
   `inputs_changed = true`.

`policy_evaluations.mode` is `live`, `what_if`, `shadow` or `backtest`. A scenario is stored as `what_if` with the same
shape, so any result can be replayed from its stored inputs. `staff_file` and `outcome_blockers` call `refresh`, so a file is
never stale when read.

### 6.3 Recorded checks, exceptions, notes

| Action | Function | Table and rules |
|---|---|---|
| Record a check | `record_check` | `verification_checks` (`kind`, `result clear | issue_found`, `note` required, `amount` for existing exposure or proven other income, `recorded_by`). Newest per kind counts. Refresh follows |
| Raise an exception | `raise_exception` | `policy_exceptions` (`rule_id`, `reason`, `compensating_factors`, `expires_on`, `status raised`). Refused for a prohibited rule. Only for rules in `needing_exception` |
| Review or return | `review_exception` | `status reviewed` or returned with `return_reason`; **the reviewer must differ from the person who raised it** |
| Unreviewed rules | `_unreviewed_rules` | A needing-exception rule has no `reviewed`, unexpired exception |
| Note a point | `look_at` → `_note` | `file_notes` kind `looked_at`, `item_key` from `points_of` (every `differs` comparison and every `review` result), `subject` as it was then; a note stops counting when the subject changes (`applies`) |
| Mark a condition met | `mark_condition_met` | `file_notes` kind `condition_met`, key `met_key(condition)` (stable over wording) |
| Mark a debt paid off | `mark_paid_off` | `file_notes` kind `paid_off`, keyed `debt:<source>:<n>`, with `balance` and `monthly_payment`; refused if the marked debts would exceed the loan |
| Correct answers | `correct_answers` | A new `application_versions` row with `reason`; refused for amount and term; the borrower's own version stays |
| Set a file aside | `lending/.../set-aside` | `documents.set_aside_*`; every reader skips it |

`file_notes` is add-only; the newest note about an item counts.

### 6.4 Requests and messages

`request_information` creates an `information_requests` row (`open`) and moves `with_our_team → more_information_needed`.
`cancel_request` (`cancelled`) returns the case to `with_our_team`. The borrower's `request-answered` sets `closed` and the
status goes to `checking_documents` or `with_our_team` by whether any file is still being read. `release_message` writes a
`borrower_messages` row (wording checked by `check_wording`).

### 6.5 Revised terms

```
simulate(amount, term) ─► policy_evaluations (what_if), nothing else changes
send_terms ─► simulate again ─► send_blockers == [] ─► loan_term_proposals (sent) ─► status waiting_for_response
borrower: respond_to_terms(accept) ─► accepted | not_accepted ─► status with_our_team ─► refresh (on accepted terms) ─► new memo needed
expire_terms ─► on open or answer after revised_terms_days ─► expired ─► with_our_team
withdraw_terms ─► withdrawn ─► with_our_team
```

- `simulate` refuses an amount or term that is not positive (422 `invalid_terms`) and an amount above the request (422
  `above_request`).
- `send_blockers` (409 `terms_blocked`) returns a reason for each of: a required check not recorded; any prohibited
  result; any cannot-check result; `R-RESIDUAL` not within; a needing-exception rule without a reviewed exception; a file above
  Credit Officer authority with no second reviewer's record on the current memo.
- `terms_expire_on(sent)` = the `sent` date plus `revised_terms_days`. `expire_terms` runs when anyone opens or answers the file;
  there is no timer.
- `current_terms` returns the requested terms, or the newest accepted proposal. `Proceed` is blocked when an accepted set
  has `inputs_changed`.
- A borrower who withdraws also closes a `sent` set (as `withdrawn`). One open set at a time.

### 6.6 Memo, conditions, sign-off

- `draftCreditMemo` (`POST /lending/cases/{id}/memo`): requires an unlocked file, calls `refresh`, then
  `agent_jobs.start_agents(..., "personal_loan")` which queues `run_agents`. The response is the file; the memo is on it when
  the job ends. A job already active for the case answers with itself.
- `agents.personal_loan.run_pl_underwriting` writes the next `reports` version (`kind=credit_memo`, `source=agents`) with
  `findings`, `review_conditions` and `sections.evaluation_id` (the evaluation the memo describes). With
  `PIPELINE_LLM=fake` the memo is the figures and checks alone.
- `memo_is_current` (personal loan): `sections.evaluation_id` equals the latest live evaluation. Any change makes a new
  evaluation, so the memo is **out of date** until redrafted. For mortgage it is always true.
- A new memo carries accepted conditions over; those marked met stay met unless the wording changes (the key is
  `met_key(condition)`).
- `decide_condition`: `accepted | edited | rejected`; `edited` and `rejected` need a reason; the agent's text is never overwritten.
  `add_condition` adds `source=user`.
- `sign_off_memo`: refreshes; needs a memo (`no_memo`) that is current (`memo_out_of_date`); one signature per person
  (`already_signed`); refuses while any condition is `pending` (`conditions_pending`) unless returning. The first record is
  `stage=first`, the next `stage=second`. **Only the second record can be a return** (`nothing_to_return`), and a return needs
  a note. The report becomes `signed_off` if the signer is the second, or if no second review is needed
  (`second_review_reasons` empty); otherwise `in_review`.

### 6.7 Outcome

`record_outcome(case, outcome, reasons)`:

1. `require_unlocked`; `check_wording(reasons)`.
2. `outcome_blockers`: status must be `with_our_team` or `open`; a signed-off, **current** memo; `Refer` by the same person
   twice is refused; and for `Proceed` additionally no prohibited rule, no cannot-check result, no pending check, every
   needing-exception rule has a reviewed exception, every point noted, every condition decided and each accepted or edited one
   marked met, and no accepted revised set with `inputs_changed`.
3. Insert `application_outcomes` (outcome, reasons, `report_id`, `evaluation_id`, `proposal_id`, amount, term, rate from the
   evaluation's `annual_rate`, currency). **Rows are only added.**
4. For `Proceed` and `Do not proceed` move to `outcome_recorded` (locked). `Refer` changes nothing.
5. Audit `outcome.recorded`.

`reopen` needs `outcome_recorded` and a reason, moves to `open` (staff case) or `with_our_team` (borrower case), and logs
`outcome.reopened`. `require_unlocked` (`UnderwritingError`) and `require_open_file` (API) refuse uploads, corrections,
reruns, exceptions, revised terms and new memos while locked.

### 6.8 Status machine

`case_status.ALLOWED`; every move goes through `move()`, which checks the table, updates `cases.status` and writes
`case_status_history` and an audit event. The full table is in the FSD section 9 and [state-machines.md](state-machines.md).

## 7. The underwriting agent

`agents/personal_banking/graph.py` has its own graph on the same shared steps as the mortgage copilot
([tsd-mortgage-copilot.md](tsd-mortgage-copilot.md) section 6.3): `research` (the Supervisor, whose tools are the
sub-agents, wrapped as tools, and a code-only `coverage` tool), then `write`, `critic`, `redraft`, `guardrails` and
`finalize` from `agents/common/nodes.py`. There is no fixed-questions path for personal loans. The agents are LangChain
`create_agent` agents; a map of the folder is `backend/app/agents/README.md`. The personal loan specific parts:

| Piece | Detail |
|---|---|
| Dossier (`personal_banking/case.build_dossier`) | Figures with working, rule results, declared against documented, recorded checks. Never the borrower's documents |
| Findings (`personal_banking/case.build_findings`) | One per rule not within policy, one per difference, one per check still to record; priority `significant`, `attention` or `information` |
| Policy library | A `RagStore` of its own (`policy_store`; hybrid search, vectors in memory): v0.9 clauses, the Barbados addendum and rate sheet (each value with a sentence saying what it means) and five short summaries of Barbados rules (`backend/config/credit_policy/barbados/*.md`, loaded by `barbados_sources`; `kind: lender_overlay`, `label: illustrative`, each with a notice) as passages. **Kept out of mortgage searches and the reverse** |
| What-if tool | The same `evaluate` on other amount and term. Allowed figures: `annual_rate, instalment, total_repayable, debt_service_ratio, residual_income, unsecured_exposure, debt_payments_counted` |
| Checks | The shared checks, plus `without_counts`: any sentence in which the model counted what is on the file ("three findings") is removed, because code does the counting |

| Agent | Task name | Prompt | Tools |
|---|---|---|---|
| Supervisor | `supervisor` | `pl-supervisor@3` | `ask_policy_researcher`, `ask_whatif_analyst`, `coverage` (the first two are the sub-agents, wrapped as tools) |
| Policy researcher | `guideline_researcher` | `pl-researcher@3` | search and read policy passages |
| What-if analyst | `whatif_analyst` | `pl-whatif-analyst@2` | the what-if tool |
| Writer | `underwriting_writer` | `pl-writer@2` | none |
| Critic | `critic` | `pl-critic@4` | look up a stored result, check wording |

The memo narrative has four parts: `summary`, `strengths`, `points_to_review`, `questions`. Run configuration (the agents'
settings version and the policy pack's name, version, label and hash) is stored in `analysis_runs.config_versions`
(`feature = personal_loan`).

## 8. Chat and dashboard

**Chat** (`agents/chat.py`, `portfolio-chat@2`; routes `/chat/messages`, `/chat/conversations`): the model picks from
`list_cases`, `count_cases`, `case_summary`, `case_documents` and `loan_policy`. `loan_policy` returns every limit, rate and
quoted clause, written out by code, so the policy is read in full and never searched; answers cite rule IDs that open to their text. Code
runs the queries and does all counting; the model words the answer; then every figure, case reference and rule ID must
have come from a look-up, and decision wording is removed. Draft cases are invisible. Conversations are stored in
`chat_conversations`, `chat_messages` and `chat_tool_calls`.

**Dashboard** (`lending_views.dashboard`): per product a card of cases by status, needing attention and oldest waiting; recent
cases from both; for personal banking `_portfolio` adds outcomes recorded, a debt service spread and the exception rate
against `portfolio_exception_share_max`. Arrears and loss triggers read `Cannot check`. USD and BBD are never added.

## 9. Configuration (personal loan specific)

| File | Holds |
|---|---|
| `credit_policy/*.yaml` | The policy pack (section 4.1) |
| `synthetic_bureau.yaml` | The demo bureau, by national ID number |
| `portal.yaml` | Products, documents asked, consent wording, intake sentences, income comparison level (10%) |
| `auth.yaml` | Permissions |
| `agents.yaml`, `llm.yaml`, `skills.yaml` | Agent budgets and graph switches; models per task |
| `thresholds.yaml`, `validation.yaml`, `ingestion.yaml`, `document_fields.yaml` | Shared document settings; field lists for the Barbados types |
| `pl_rag.yaml` | The policy library's own limits on linked passages |
| `evaluation.yaml` | The judge's agreement target (0.85 on 30 rated rows) and live sample rate (0, off) |

## 10. Database

| Table | Holds | Rules |
|---|---|---|
| `cases` | `product`, `market`, `source`, `status`, `reference_date`, `last_activity_at` | `status` is kept only here |
| `applications` | One per case: `product`, requested `amount`, `term_months`, `purpose`, `currency_code`, `submitted_at`, `borrower_user_id` | Requested terms are never edited. Unique per case |
| `application_versions` | `(case_id, version)` unique, `answers` JSONB, `reason`, `created_by` | Never overwritten |
| `application_consents` | `consent_key`, `wording`, `wording_version`, `accepted_by` | |
| `information_requests` | `message`, `status open | closed | cancelled`, `closed_by/at` | |
| `borrower_messages` | `body`, `released_by` | The portal shows only these |
| `case_status_history` | `from_status`, `to_status`, `reason`, `actor_id` (null: system) | |
| `verification_checks` | `kind`, `result`, `note`, `amount`, `currency_code`, `recorded_by` | Newest per kind counts |
| `policy_evaluations` | `mode`, `pack_version`, `pack_hash`, `inputs`, `results`, `figures`, `lane` | Inputs snapshot; replayable |
| `policy_exceptions` | `rule_id`, `reason`, `compensating_factors`, `expires_on`, `status`, `raised_by`, `reviewed_by/at`, `return_reason` | Reviewer differs from raiser |
| `loan_term_proposals` | `amount`, `term_months`, `annual_rate`, `instalment`, `total_repayable`, `evaluation_id`, `status`, `inputs_changed`, `sent_by`, `responded_at` | |
| `file_notes` | `kind`, `item_key`, `subject`, `note`, `applies`, `monthly_payment`, `balance`, `recorded_by` | Add-only |
| `application_outcomes` | `outcome`, `reasons`, `report_id`, `evaluation_id`, `proposal_id`, `amount`, `term_months`, `annual_rate`, `recorded_by` | Add-only |
| `reports` / `findings` / `review_conditions` / `sign_offs` | `kind=credit_memo`; conditions and sign-offs as in mortgage | A new version starts the review again |
| `documents`, `pages`, `lines`, `extraction_runs`, `fields`, `flags` | The shared document tables, with the Barbados types | `set_aside_*`, `supplied_by` (borrower, bank, staff) on `documents` |
| `agent_runs`, `agent_tool_calls`, `agent_checkpoints`, `agent_checkpoint_writes`, `analysis_runs` | Agent trail; `analysis_runs.feature = personal_loan` | |
| `chat_conversations`, `chat_messages`, `chat_tool_calls` | The staff chat | |

All carry `tenant_id` (row-level security), money in `NUMERIC(14,2)`, rates in `NUMERIC(9,6)`, and a `currency_code`
(`BBD`). Enum columns are `VARCHAR` with `CHECK` (`enum_type`). Migration `0042_lending_copilot` created the lending tables;
`0043_review_gaps` added `file_notes` and `application_versions.reason`; `0045_policy_lab` is the policy lab's.

## 11. API

Base path `/api/v1`. Contract: `contracts/openapi.yaml`.

### 11.1 Borrower (`/borrower`)

As in the mortgage TSD section 5.2, plus `POST /applications/{id}/revised-terms` (`{accept: bool}`).

### 11.2 Staff (`/lending`)

| Method and path | Purpose | Notes |
|---|---|---|
| `GET /dashboard`, `GET /cases` | Dashboard; case list | `product` filter |
| `GET /cases/{id}` | The whole file: case, documents, comparisons, results, figures, checks, exceptions, points, debts, terms, memo, outcomes, job state | Runs `refresh` first |
| `POST /cases/{id}/checks` | Record a check | `{kind, result, note, amount?}` |
| `POST /cases/{id}/exceptions`, `POST .../exceptions/{eid}/review` | Raise; review or return | 403 if the reviewer raised it |
| `POST /cases/{id}/points` | Note a point looked at | |
| `POST /cases/{id}/debts` | Mark a debt paid off or counted again | |
| `POST /cases/{id}/answers` | Correct the borrower's answers | `reason` required; not amount or term |
| `POST /cases/{id}/information-request`, `.../information-request/cancel`, `POST .../messages` | Ask, cancel, release a message | |
| `POST /cases/{id}/terms/simulate`, `.../terms/send`, `.../terms/withdraw` | Revised terms | |
| `POST /cases/{id}/memo` | Start the underwriting agent | 202-style: the response is the file |
| `POST /cases/{id}/memo/conditions`, `.../memo/conditions/{cid}`, `.../memo/conditions/{cid}/met` | Add, decide, mark met | |
| `POST /cases/{id}/memo/sign-off` | Sign off, or return (`returned`, `note`) | |
| `POST /cases/{id}/outcome`, `POST .../reopen` | Record; reopen | `{outcome, reasons}`; `{reason}` |
| `POST /cases/{id}/documents/{doc}/set-aside` | Set a file aside | reason required |
| `GET /jobs/{id}` | Job status | Polled while a memo runs |

Errors are `{code, message}`: `terms_blocked`, `invalid_terms`, `above_request`, `outcome_blocked`, `memo_out_of_date`,
`no_memo`, `conditions_pending`, `already_signed`, `nothing_to_return`, `not_locked`, `file_locked`, `incomplete`,
`check_documents`, `wrong_status`, `no_terms`, `not_found`. Staff routes on a non-personal-loan case answer 404.

## 12. Evaluation and testing

On 16 December 2026 `uv run pytest` passed: 3,601 passed, 9 skipped, 43 live tests not selected; the golden tests are part
of that run. With `-m live`, 16 passed on Bedrock and 27 were skipped for lack of other providers' keys.

| Area | Files (under `backend/tests`) |
|---|---|
| Rules and sums, to the cent | `golden/test_personal_loan_golden.py`: the policy's 36.25% example, the Barbados example (412.74, 16.25%, 802.22), instalment with no interest, DSR bands, money-left minimum, missing figure wins the lane, unconfirmed value not used, 14-day terms, recorded sanctions issue, no score is thin file, pensionable age rises with the date |
| Policy pack and clauses | `services/test_policy_clauses.py`, `services/test_policy_library.py` |
| Borrower journey | `db/test_lending_journey.py` (sign-up to recorded outcome; revised terms; asking for more, replacing files, withdrawing), `db/test_borrower_checks.py` |
| Review gaps | `db/test_pl_review_gaps.py` (document ages, notes before `Proceed`, corrections, expiry, withdrawal) |
| Agents | `db/test_pl_underwriting_agents.py` |
| Access | `db/test_endpoint_matrix.py`, `db/test_account_access.py`, `api/test_roles.py`, `db/test_row_level_security.py` |
| Chat | `db/test_chat_api.py` |
| Scores and evaluation | `llm/test_tracing.py`, `agents/test_scores.py`, `evaluation/test_judge.py`, `evaluation/test_pl_underwriting_eval.py` |
| Contract | `api/test_contract_*.py` |
| Gap | No test targets day-first date reading or `BDS$` amounts directly |
| Frontend | `npm test`: portal, file, queue, dashboard, chat and the banned-wording test |

**Agent evaluation (LangSmith).** `backend/app/evaluation/pl_underwriting.py` holds a dataset named
`pb-underwriting-agent`: one example for each demo case (PL-0001 to PL-0003), whose inputs are only the case reference and
whose reference outputs are assertions (short claims a good memo must meet). The target runs the agent in-process on the
case and rolls the database back, so an experiment adds no memo version. Every assertion is graded by code, not by a model:
citations resolve, no decision words, no counted findings, figures are the calculator's, conditions stay pending, no agent
failed, each unrecorded check has a "Record the ... check" condition, and the Barbados AML summary is cited while the AML
check is unrecorded. Two extra scores give the share passed and the number of things the code checks removed. Commands
(run in the api container): `python -m app.evaluation.pl_underwriting sync | run | local` (`local` prints the grades and
uploads nothing; `--no-judge` leaves the judge out; `run --summary <file>` appends the mean scores). `sync` adds missing
examples and updates changed ones. Unit tests for the checks are in `tests/evaluation/`. Because the models are not
deterministic, compare experiments over several runs, not one.

**AI quality judge** (`evaluation/judge.py`, 16 December 2026). The code assertions do not say whether a sentence is
good, so a second model (task `quality_judge`, Claude Sonnet 4.6, prompt `quality-judge@1`) reads the memo beside the facts it
was written from and answers three pass or fail questions, one call each, with a reason: `judge_supported_by_facts`,
`judge_clear_to_reader`, `judge_no_implied_outcome` (1 is a pass). Facts and memo are data to it, not instructions, and a
reason containing a decision word is withheld. **Its grades have not been checked against a person**, so nothing alerts on
them. `judge sheet` writes memos to rate, `judge agreement` compares the ratings with the judge; the first sheet of 30 is
`data/evaluation/pl_memo_ratings.csv`, not yet rated. The worker can also judge a share of live memos after saving them
(`judge_live`, `live_sample_rate`, off). Steps: [monitoring.md](monitoring.md).

**In CI** (`.github/workflows/ai-eval.yml`): the live tests and this experiment, weekly and by hand, never on a pull
request. It has not yet run on GitHub. There are only three demo cases, so the experiment covers little variety.

**Search comparison.** `backend/app/evaluation/pl_retrieval.py` (`python -m app.evaluation.pl_retrieval`, in the api container) searches the policy library four ways (keyword, meaning, hybrid, hybrid with graph) on 18 questions with known passages. Vectors are held in memory, so nothing is written to `rag_chunks`. On 11 December 2026, after the addendum passages were given plain-language sentences, it found 6, 14, 15 and 15 (16 with two graph hops) of 16 answerable questions. The agents now use hybrid search: `prepare_policy_store` (`personal_banking/case.py`) attaches an in-memory `MeaningIndex` before the agents run and falls back to keywords if the embeddings model is unavailable. The library's own graph limits (2 hops, 3 passages) are in `config/pl_rag.yaml`, read by `personal_loan_rag_config`. After the Supervisor has run, `with_checks_task` adds a policy lookup, beyond `max_research_tasks`, for any unrecorded check no policy task covers (recorded as `added_for` in the plan).

Method notes: the engine is pure, so a result is a function of the pack and the stored inputs; `policy_evaluations` keeps the
inputs so any result can be replayed. A stored snapshot is compared against the new inputs before a new row is written.

## 13. Security and guardrails

| Control | How |
|---|---|
| Borrower isolation | `portal.owned`; the borrower view is an allow-list; staff routes refuse borrowers |
| Fail closed on product | `lending._personal` and the case lookups answer 404 for another product |
| Second person | Exception review (different from raiser); second memo sign-off; the next outcome after `Refer` |
| Locked file | `require_unlocked` and `require_open_file` |
| No decision wording | `pl_underwriting.check_wording` for reasons and notes; agent text through `llm/checks` and the final wording pass; `credit_policy.DECISION_WORDING` keeps policy lines with banned words off screens (counted, not shown) |
| Evidence | Every figure has working; every comparison and fact keeps the line it was read from (`sources`) |
| Prompt injection | Prompts say document text is data; inputs cleaned; outputs checked by code |
| Logs | IDs, task names, token counts, error classes only |
| Not hardened | No rate limit, lockout, token revocation, email check or file scanning; synthetic data only |
| Tracing | When `LANGSMITH_TRACING` is on, full prompts including document text go to the tracing service (see the mortgage TSD section 10.3). The scores added to each trace are numbers only |

## 14. Running and releasing

```bash
make up && make migrate && make data
make reset-demo ARGS="--upload"            # seeds users and cases, reads documents with the model
make reset-demo ARGS="--upload --fake-reader"
```

- Demo borrowers: Marcus Alleyne (within limits), Shanelle Greenidge (high debt ratio), Trevor Boyce (arrears, low score).
  Their synthetic documents are dated relative to the day they are generated; regenerate before a demo or the age rules will
  read *cannot check*.
- Changing a policy value: edit the file, raise its `version`, update golden tests that assert the old value, restart the API
  and worker. Runs made before show a different `pack_hash`; the next `refresh` writes a new evaluation.
- The memo takes about 40 seconds on a real model.
- `PIPELINE_LLM=fake` turns models off: figures, rules and lanes still work and the memo is figures and checks only.

## 15. Technical limits and next steps

| Limit | Possible next step |
|---|---|
| Bureau is a YAML lookup | Replace `services/bureau.py` with a real connection |
| Checks (employer, sanctions, existing borrowing, other income) are typed notes | Integrate services; attach evidence documents |
| Fees and stamp duty unset | Supply `RS-06`; extend `monthly_instalment` consumers and `total_repayable` |
| Revised terms close on the next open, not a timer | A scheduled job |
| Authority levels recorded, not enforced | A second staff role and a permission per level |
| `refresh` reruns the whole evaluation on every read | Cache by input hash (the comparison is already done, the evaluation is not) |
| The quality judge is unchecked and live judging is off | Rate the sheet, tune the prompt, then set a sample rate |
| Three demo cases for evaluation | Add cases with other shapes |
| Day-first dates and `BDS$` amounts have no direct test | Add tests in `tests/services/test_normalize.py` |
| One staff role | Separate underwriter, credit officer and policy roles |
| Salaried residents only | Income methods for other employment types |
| No emails | A delivery integration with its own design |
| Portal not hardened | Rate limit, lockout, email verification, scanning |
