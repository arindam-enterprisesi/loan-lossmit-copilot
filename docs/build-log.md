# Build log: where we stood in for someone else's work

Abhay's backend work often needs something Arindam (agents, LLM gateway, contract) or Amogh (frontend)
has not finished, or something outside the team (model access). When that happens we build against a
stand-in so nobody is blocked, and we write it down here so the stand-in is swapped for the real thing
and never mistaken for it. All data is synthetic.

**How to keep this log.** Add a row whenever a task uses a mock, a seed or a fake because a dependency
is not ready. Say what is real and what is not, where the stand-in lives, and exactly how to swap it.
When it is swapped, change the status to **Swapped** and add the PR; do not delete the row. Newest
dated entry goes first.

Status: **Open** (still a stand-in), **Planned** (will be a stand-in when the task is built),
**Swapped** (the real thing is in), **Decision** (not a stand-in; waiting on someone to decide).

## Waiting on Arindam

| # | Our task | What we need from him | Stand-in we use now | How to swap | Status |
|---|---|---|---|---|---|
| A1 | Classify and extract in the document pipeline (D3) | `app.llm.tasks.classify` and `extract` (merged, #1 and #7) **and a model provider that can be called**. No provider works through the app yet: Bedrock now answers for Sonnet 4.6 and Haiku 4.5 through bedrock-runtime, but the app's adapter calls the Mantle endpoint, which is still denied (see X1 and D4); Gemini on a free key is slow and failed 10 of 18 calls; OpenAI has no credit. | `PIPELINE_LLM=fake`: the rule-based `FakeClassifier` and `FakeExtractor` in `backend/app/services/fake_reader.py`. Every extraction run records `provider: fake`, so it is never taken for a model's. It reads the generated pay stub (with its printed pay frequency), bank statement, credit report, mortgage statement and mortgage assistance application, and only the title of the other types (D7). It does not read year-to-date per earnings line, so income uses its documented fallback (overtime 444.02 and bonus 228.74 from the current amount, not 444.41 and 228.34 from year to date). It cannot do the auto-detect of a mislabelled file (demo step 2) or switch providers (step 6). | Get one provider working (`python -m app.llm.smoke --provider all`), set `PIPELINE_LLM=auto`, re-read the demo documents with `make reset-demo` (without `--fake-reader`). Check Daniel's income gives 444.41 and 228.34. | Open |
| A2 | Hardship profile for demo step 5 (D5, read side) | `read_hardship_letter` and hardship@1 (merged, #9) **and a working provider** (A1). | A **seeded sample**: the Feature Design 7.8 reading in `backend/app/db/demo/angela_hardship_profile.json`, stored by `app/db/demo/hardship.py` as a run with `source: seeded_sample`. It is not a model's reading, but code still checks every quote against the letter's lines, so `verified` is real. A test keeps the file identical to Arindam's `angela_reply()`. | D6: a service calls `read_hardship_letter` and stores a new run with `source: model`. `GET .../hardship-assessment/latest` returns the newest run, so the seed becomes history. | Built (D6): `POST /hardship-assessment` runs `read_hardship_letter` and stores a `model` reading beside the sample; real readings still need A1 |
| A3 | Income analysis explanations (D4) | `income-explain@1` and `check_figures` (merged, #9) **and a working provider**. | Not wired. The result carries `explanations: []` and `explanations_note: "explanations not generated"` (`backend/app/api/schemas/income.py`). The flags themselves are computed in code and shown. | Call the explanation after the flags are stored, check it with `check_figures`, fill `explanations`. Needs A1. | Open |
| A4 | Contract entries for the endpoints we built (D4 and D5) | The contract has only TODO comments for income, the page image and hardship, and nothing for the completeness override or the `needs_review` values. | We built to the Feature Design paths and wrote the YAML for Arindam to paste into his own contract PR: `docs/contract-proposal-d4.md` (sections 1 and 2 from D4, 3 and 4 from D5). `contracts/` is not touched. Until it lands, Amogh's types for these cannot be generated from the contract. | Arindam merges the YAML; then compare the shapes with a contract-alignment test as done for completeness. The hardship POST, confirmations and budget YAML follow on D6. | Open |
| A5 | D6 assets analysis (Feature 3) | `label_transactions` (merged, #7) **and a working provider**. | **Built (D6, C4):** `backend/app/services/transaction_labels.py` has a `TransactionLabeller` protocol. `LlmLabeller` wraps `label_transactions` (a line still unlabelled after one retry becomes "other, needs review", as the Feature Design says). With `PIPELINE_LLM=fake`, `FakeLabeller` uses keyword rules instead: it reproduces every label in both generated scenarios (a test checks that) but has no judgement, so an unknown payee is just "other" and is never marked for review. | Same as A1: set `PIPELINE_LLM=auto` once a provider works and the run uses `LlmLabeller`. | Open (real labelling needs A1) |
| A6 | D6 HITL endpoints, read-side routers (reports, findings, agent runs) | The report, finding, condition and agent-run shapes in the contract (his D5 contract PR) and the agents themselves (D7 and D8). | **Built (D6, C6 and C7):** the endpoints and `services/report_writer.py` (the way his graph writes a report). A **seeded sample** fills them: Daniel's draft underwriting report with eight findings and six conditions (`app/db/demo/daniel_underwriting_report.json`), and Angela's waterfall, lender view and draft report (`angela_lm_recommendation.json`). Every response says `seeded_sample`, and so does the report, its agent runs and the run. The agent run log is hand-written, not an agent's. | D7 and D8: the same tables get real output through `report_writer`; the endpoints are unchanged. The waterfall and lender view now come from the rules engine (D7, C10, below); the seeded waterfall stays as history. | Open (D8: the agents' report) |
| A7 | D7 rules engine (Feature 8): "hardship resolved" and months delinquent | `hardship@1` has no `resolved` duration, and no document field carries months delinquent. | **Built (D7, C10):** "hardship resolved (confirmed)" is `not_met` once the duration is confirmed (it is `temporary`, `long_term` or `unknown`), with a note that a reviewer can override it with a reason. Months delinquent is read from `loan_records`, the simulated servicing record (`source: synthetic`, seeded from the scenario by `app/db/demo/loan_record.py` and `make reset-demo`). | Arindam adds `resolved` to the duration categories if he wants the rule to be able to meet; the statement's `payments_past_due` joins the mortgage statement schema if months should come from the document. | Open (decision) |
| A8 | D7 credit report analysis (Feature 4) | A `credit_report` extraction schema that emits the field names in `backend/config/document_fields.yaml` (scores, the full tradeline rows, inquiries, alerts). | **Built (D7, C11):** `services/credit.py` (pure), `credit_runs.py`, tables (migration 0009), `POST/GET /cases/{id}/credit-analysis`. It reads whatever fields the pipeline stored for the newest credit report; the golden and API tests seed Daniel's report as the reader would leave it. With `PIPELINE_LLM=fake` the rule-based reader now reads the generated credit report (D7, C12), so the live demo shows the analysis and Feature 3 reconciles the debts (693.00, DTI 44.70%); a real model needs Arindam's schema to do the same. | Arindam's `credit_report` schema emits the field names; re-read the report with `make reset-demo`. The annotation endpoint (`PATCH .../items/{item}`) is not built. | Open |

### Decisions and problems in Arindam's area (not stand-ins; we did not edit his folders)

| # | What | Why it matters | Status |
|---|---|---|---|
| D1 | `rag_chunks.embedding` is `vector(1024)` in the schema doc but `backend/config/llm.yaml` sets 1536 dimensions. | One embedding model is fixed per index. Needed before the D6 migration. | Decided 2026-12-02: `amazon.titan-embed-text-v2:0`, 1024 dimensions (`specs/001-hybrid-guideline-search/research.md`, R1). **Done (2026-12-03):** migration 0034 (`rag_chunks`) and the `llm.yaml` change. Search by meaning was switched on the same day as an untuned demo setting (see the entries). |
| D2 | `llm_calls` was due on D2 and never built; the gateway only logs. | Build it in the D6 shared migration, or drop it and rely on the log. | Decision |
| D3 | A blank `AWS_PROFILE=` in `.env` (what `.env.example` produces) makes the Bedrock client fail with `ProfileNotFound: The config profile () could not be found`, before it reaches AWS. `app/storage.py` already strips blank AWS variables (`drop_blank_aws_env`); the LLM path does not. | `python -m app.llm.smoke --provider bedrock` cannot run until the line is removed from `.env`. Fix: call `drop_blank_aws_env()` before building the client. | Open |
| D4 | `BedrockClaudeAdapter` builds `AsyncAnthropicBedrockMantle` (`app/llm/adapters/anthropic.py`), and the AWS user is still denied `bedrock-mantle:CreateInference`. The SDK's runtime client (`AsyncAnthropicBedrock`, InvokeModel) works with the models the platform engineer named on 2026-11-23 (`global.anthropic.claude-sonnet-4-6`, and Haiku 4.5 under its full id `global.anthropic.claude-haiku-4-5-20251001-v1:0`; the short name is rejected). With that one client swapped in memory, the app's smoke, classify, extract, label, hardship and explain checks passed on both. | **Done in code, not yet committed (2026-11-23, at Abhay's request):** `BedrockClaudeAdapter` now builds the runtime client; its test is updated. Arindam's file, so he should review it. The app's own smoke checks then passed unpatched on Haiku 4.5 (all six) and Sonnet 4.6 (smoke, classify, label, hardship). Still to do: point the config at one of these models (Haiku 4.5 without `effort`, see D5), then set `PIPELINE_LLM=auto` so A1 to A3 can be swapped. | Swapped (uncommitted) |
| D5 | Haiku 4.5 rejects the `effort` option ("This model does not support the effort parameter"), and `llm.yaml` sends it for Bedrock and for several tasks. Sonnet 4.6 accepts it. | Any config that names Haiku 4.5 must leave `effort` out for it. | Done (2026-12-03): Bedrock now uses Haiku 4.5 in `llm.yaml` (and the local copy), and the Claude adapter does not send `effort` to it. The Bedrock smoke checks and the live tool-calling test passed; the agents, guideline answers and the provider evaluation have not been re-run on Haiku. |

## Waiting on Amogh

| # | Our task | What we need from him | Stand-in we use now | How to swap | Status |
|---|---|---|---|---|---|
| M1 | The frontend running against the real backend | `NEXT_PUBLIC_USE_MOCKS=false` and real calls in `frontend/src/lib/api.ts`. On main it defaults to mocks, and in real mode `getPageImage` answers "none" (a blank page). | His mock store (`frontend/src/mocks`). We checked the demo flow through the real API in a scratch walkthrough (login, documents, page image, CORS preflight, net-pay correction, income, hardship), not through the screens. | He calls `GET /cases/{id}/documents/{id}/pages/{n}` in `getPageImage` and maps `expires_at` to `expiresAt`; set mocks off; run `make reset-demo` for data. | Open |
| M2 | Income, completeness and hardship screens | Calls for them. `api.ts` on main has cases, documents, jobs, extraction, review, type change and page image only. His `feat/amogh/income-completeness` branch was not merged at last fetch, and we have not seen the hardship profile screen. | Our endpoints are built and tested (`income-analysis`, `completeness`, `hardship-assessment/latest`), and `make reset-demo` seeds Daniel's documents and Angela's profile so a screen has real data the moment it calls them. | He wires the calls; paths are in the README and `docs/contract-proposal-d4.md`. | Open |
| M3 | Login | A login screen and call. The backend `POST /api/v1/auth/login` exists; `api.ts` on main has no login call. | The seeded demo users (`underwriter`, `lm_specialist`, `lm_reviewer`, `admin`, password from `DEMO_PASSWORD`). | He adds the login screen and sends the bearer token on each request. | Open |

### What we have already done for Amogh

| What he asked for | Done | Where |
|---|---|---|
| CORS so the browser can call the API | 2026-11-23 | `CORS_ORIGINS`, `install_cors` in `backend/app/main.py` |
| A link to each page image | 2026-11-23 | `GET /cases/{id}/documents/{id}/pages/{n}` |
| The document endpoints on main | PR #10 merged | |
| Real or seeded data to build against | 2026-11-23 | `make reset-demo` |

## Lending Copilot stand-ins (2026-12-07)

| # | What is not real | Stand-in | How to swap | Status |
|---|---|---|---|---|
| L1 | Credit bureau report for personal loans | `backend/config/synthetic_bureau.yaml`, matched on the made-up ID number (`app/services/bureau.py`). An unknown number has no score. | Replace `bureau.lookup` with the bureau's service. | Open |
| L2 | The servicer's loan register for hardship matching | `backend/app/db/demo/servicing.py`: two invented loans (8800412288, 8800550031). | Read the servicer's system, or the SAP copy once it carries an investor. | Open |
| L3 | Barbados borrowers and their documents | `data/synthetic/barbados.py` (three applicants, five documents each). The rule-based reader reads their "Label: value" layout. On 7 Dec all 15 were also read correctly by the real model (Bedrock). | Replace with real documents: layouts will vary. | Open |
| L4 | Barbados policy values, rate sheet, retirement age | `backend/config/credit_policy/`, all labelled illustrative; v0.9 is a draft template made with Copilot. | CIBC supplies confirmed values. | Open |
| L4b | Barbados regulatory summaries the personal loan agents cite | `backend/config/credit_policy/barbados/*.md`: short paraphrases (not copies) of the Central Bank AML/CFT Guideline (Nov 2021), Market Conduct Guideline (Jul 2024) and Credit Risk Management Guideline 2012:01, and of the Fair Credit Reporting Act and Data Protection Act **as read from the Bills**, on 11 Dec 2026. No reuse terms were found on the sources. No Barbados source sets a debt service, residual income or score limit. | Compliance checks each summary against the official text and the enacted Acts, and the bank adds its own rules. | Open |
| L5 | Underwriting copilot and chat answers | Prompts `pl-supervisor@2`, `pl-researcher@2`, `pl-whatif-analyst@1`, `pl-writer@1`, `pl-critic@2` and model task `portfolio_chat`. Automated tests use a scripted stand-in. Tried by hand against Bedrock on 7 Dec: one demo application and a few questions, not an evaluation. The policy library the researcher searches is built from `clauses.yaml` and the parameter files, by hybrid search (keyword plus meaning, vectors in memory) since 11 Dec 2026. | Build an evaluation set before relying on the wording. A first set exists (11 Dec 2026): three demo cases graded by code assertions in LangSmith (`app/evaluation/pl_underwriting.py`); it does not judge how good the wording is. | Open |
| L6 | Delivery of messages and letters | Shown in the borrower portal only. Nothing is emailed or posted, and this is not a legal notice. | A delivery service, after compliance rules on it. | Open |

## Outside the team

| # | What | State |
|---|---|---|
| X1 | AWS Bedrock access for the project's IAM user. Listing works. The models first named (Haiku 5.5, Opus 5.5) are denied on both paths and were later reported unavailable by the platform engineer, who named Sonnet 4.6 and Haiku 4.5 instead. Those two work through bedrock-runtime (checked 2026-11-23 08:00 UTC). The Mantle endpoint the app calls (`bedrock-mantle:CreateInference`) is still denied for every model. | Open. This is why A1 to A3 still use stand-ins: the app cannot use the working path until D4 is resolved. Re-run the check after any AWS change; Mantle may need more actions than the first one named. |
| X2 | Tool calling (`Gateway.step`, added 2026-12-01) checked live on **Bedrock only** (a full ask-for-tool, read-result, answer round trip with Claude). The Claude API, Gemini and OpenAI paths have no credentials here, so they are checked with fakes only (`tests/llm/test_tool_calling.py`). Gemini and OpenAI go through LangChain's `bind_tools`, so they are the likeliest to differ. | Open. Set the keys in `.env` and run `uv run pytest -m live -k tool_calling`; fix any adapter difference before the agents rely on that provider for tool turns. |
| X3 | The agentic underwriting copilot (Supervisor, guideline researcher, what-if analyst, tool-using Critic; added 2026-12-01). Checked with a **real model on Bedrock only**: the Supervisor and the guideline researcher alone (`tests/agents/test_live_research.py`), and the whole copilot once on Daniel's seeded case (`tests/db/test_agent_research_live.py`), which completed with every reference a real passage and no decision wording. Everything else about it is tested with a fake model (`tests/db/test_agent_research.py`). On that real run the asset analysis was the minimal one the tests store (`stored_assets`), so the what-if analyst only had one figure to work with, and the guideline researcher used many tool calls (`tools.max_steps_by_agent` and `max_calls_per_step` in `config/agents.yaml` are illustrative and not tuned). | Open. Run the copilot on a case with a full asset analysis (`make reset-demo`, then the report endpoint with a working provider), read the run log and tool trail, and tune the budgets. Check the Claude API, Gemini and OpenAI the same way once their keys are set (see X2). |

## Changes we made in other people's folders

CLAUDE.md rule 8: no one edits another owner's folder without being asked. Every time we do, it is
listed here with who asked, so the owner can review it.

| Owner | File | What changed | Asked by | Status |
|---|---|---|---|---|
| Arindam (`backend/app/llm`) | `backend/app/llm/adapters/anthropic.py` | `BedrockClaudeAdapter` builds the SDK's bedrock-runtime client (`AsyncAnthropicBedrock`) instead of the Mantle one (`AsyncAnthropicBedrockMantle`); docstring explains why. 14 lines added, 6 removed. See D4. | Abhay, 2026-11-23 | Uncommitted. Arindam to review. |
| Arindam's area (`backend/tests/llm`) | `backend/tests/llm/test_adapters.py` | The Mantle-client test became a runtime-client test, plus one test for the `AWS_DEFAULT_REGION` fallback. | Abhay, 2026-11-23 | Uncommitted. Arindam to review with the adapter. |
| Abhay (`backend/config`), about Arindam's LLM setup | `backend/config/llm.yaml` | Comment only: "Mantle endpoint" became "bedrock-runtime, InvokeModel". No model or option changed. | Abhay, 2026-11-23 | Uncommitted. |
| Amogh (`frontend/`) | `src/components/recommendation`, `src/components/copilot`, `src/components/communications`, `src/app/[pillar]/communications`, `src/lib`, `src/mocks` | Report options, what-if scenarios, run log and notes on the recommendation screen; the new Communications screen and menu item. | Abhay (feature 002, departure D7) | Uncommitted. Amogh to be told. |

Nothing has been changed in `backend/app/prompts`, `backend/app/rag`, `backend/app/agents` or
`contracts/`: contract changes are proposed as YAML in `docs/contract-proposal-d4.md` instead.
Nothing has been changed in Amogh's `frontend/`; main's version of it was merged in as it is.

## Entries

### 2026-12-03: Intake (feature 002, tasks phase 6)

- **Simulated loan record:** intake reads investor and loan status from `loan_records`, which for the
  demo is the seeded `synthetic` record (A7). A case without one shows no investor or rule set.
- **Frontend mock (`USE_MOCKS`):** `src/mocks/intake.ts` (Angela's loan record and the recorded
  dates, in Amogh's folder, at Abhay's request, departure D7). Not tried against a running backend.
- Recorded dates are entered by a person; nothing computes from them until the compliance clock.

### 2026-12-03: Agent report and case communications (feature 002, phases 4 and 5)

- **Fake model in tests:** the agentic loss mitigation team and the communications drafter are
  tested with fake models (`tests/db/test_lm_agentic.py`, `tests/db/test_drafts_api.py`). Neither
  has been run on a real model.
- **Frontend mocks (`USE_MOCKS`):** `src/mocks/copilot.ts` (report options, what-if scenarios, run
  log) and `src/mocks/drafts.ts` (the three drafts). The draft mock holds fixed sample text and runs
  none of the backend's checks. Neither screen has been tried against a running backend.
- **Illustrative stand-ins for compliance wording:** the templates in `config/templates/lm`, the
  phrase lists in `config/communications.yaml` and the option-claim phrases in
  `config/lm_pipeline.yaml`. Real wording and disclosures have to come from compliance.

### 2026-12-03: Search by meaning switched on as a demo setting

- At Abhay's request `rag.yaml` (version 2026-12-03.1) now has `retrieval: hybrid` and
  `min_similarity: "0.27"`.
- **This is not the tuned setting.** The reworded questions are still unreviewed (T038), the sweep
  (T043) has not run, and T044 stays open. Success criteria SC-002 and SC-003 are not shown to hold.
- What 0.27 rests on: a few questions already seen, run through the local app with Titan. A relevant
  passage scored 0.271 and an uncovered question 0.267.
- To use it, a database needs migration 0034 and the process needs access to the embedding model.
  Without either, search gives keyword results and records why.

### 2026-12-03: Hybrid guideline search, built and switched off

- Built tasks T001 to T037, T039 to T042 and T045 to T046 of
  `specs/001-hybrid-guideline-search`: the `pgvector` package, migration 0034 (`rag_chunks`),
  `Gateway.embed`, the new `rag.yaml` settings, rank fusion, `RagStore.retrieve()`, preparation of
  the passages' vectors with fallback and retry, the records of how passages were found (assistant
  audit event, classic Researcher output, guideline researcher tool trail) and the evaluation with
  its comparison and sweep. `retrieval` stays `lexical`, so the running app searches by keywords.
- **Stand-in:** the tests use a fake embedding provider whose similarities the test chooses
  (`backend/tests/rag/fakes.py`). It never runs in the app. `MemoryVectorRepository`
  (`app/rag/vectors.py`) holds vectors in memory for the tests and the evaluation; the app uses
  Postgres.
- Checked against the real model: only the live test that `Gateway.embed` returns 1024-value vectors
  from Titan (`uv run pytest -m live -k titan`). **Search quality has not been measured with Titan
  through this code**; the earlier figures are the design measurement (research R2).
- **Drafted by Claude, awaiting a person:** the reworded questions
  (`backend/app/rag/eval_reworded.yaml`, `reviewed_by` and `frozen_on` empty). Abhay or Amogh
  reviews them (T038). Then the sweep (T043) and, only if it passes, `retrieval: hybrid` (T044).

### 2026-11-30, B4 link step, D2 servicing record from SAP, D3 Row-Level Security

- **B4 link step** (`services/sap_sync/mapper.py`; the same command now copies then links):
  100 parties, 100 addresses, 100 loans, 100 loan parties and 400 snapshots from the copied rows.
  Partners are keyed by SAP client and number, loans by the whole SAP key (`sarchiv` too), a loan's
  partners are found through its contract number, and the loan's main borrower is its primary party.
  It only adds: what exists is never overwritten, a rerun does nothing, nothing is written to
  schema `sap`. **Choices (flagged for review):** snapshots hold only figures SAP stores itself
  (commitment from `vdarl`; original, current and the monthly payment from the newest `vzzkoko`
  version) and are rounded half up to the cent; one snapshot per figure per day and none when SAP's
  value is unchanged; a contract number under two company codes stays two loans and its partner
  rows (which carry no company code) are skipped rather than guessed. Tests:
  `tests/db/test_sap_mapper.py`, and `tests/db/test_sap_write_isolation.py` (only `sap_sync` may
  touch schema `sap`).
- **D2 servicing record from SAP** (`services/sap_sync/loan_record.py`, `config/sap_loan_record.yaml`,
  `python -m app.services.sap_sync.build_record CONTRACT [--case LM-0001]`): balance = disbursed less
  principal repaid, payment = the newest condition's amount, arrears and months delinquent from
  planned installments that are past due and unposted, next due date from the earliest unposted
  installment or the condition's first date rolled monthly; each with its working, stored with the
  record's provenance (`source = sap_replica`). **Found:** the replica holds only each loan's
  disbursement (flow type ZDSB, 2026-11-01) and its conditions: no installments, payments, dunning
  or escrow. So the record is built honestly from that, and the derivation REFUSES (rather than
  reporting zero arrears) once an installment is due by the condition but SAP holds no installment
  or payment records. Today (2026-11-30) nothing is due yet, so every loan builds with 0 arrears.
  **Choices (flagged for review):** the flow type codes, escrow 0.00 and the investor text ("Not
  held in the SAP replica") are config values labelled illustrative; a simulated record is never
  replaced silently (the case must have it removed first); a case with another primary loan is
  refused; a refresh bumps `record_version` and keeps the earlier values in the audit event. The
  recommendation's evidence says which kind of record it read. Tests:
  `tests/golden/test_sap_loan_record_golden.py` (the data model's sample loan: 299,728.80 after
  installment 1), `tests/db/test_sap_loan_record.py`.
- **D3 Row-Level Security** (migration 0032, `app/db/tenant.py`): one forced policy on the 22
  tenant tables; the tenant comes from the login token's `tid` claim (`users.tenant_id`) and is set
  at the start of every transaction, so it cannot leak through a pooled connection. With no tenant
  set, or a row with no tenant, nothing is filtered, so nothing changes today. **Important
  (flagged):** Postgres lets a superuser or BYPASSRLS role skip policies, and the dev database's
  role is a superuser, so RLS is NOT in force there; the API logs this at startup. Connect the API
  with an ordinary role for isolation to apply. Tests: `tests/db/test_row_level_security.py` switch
  to an ordinary role inside the test's transaction. **Not done:** a way to assign tenants to users
  or cases (no screen or endpoint; by hand in the database), and background jobs run unscoped.

### 2026-11-30, SAP replica: connection through Supabase's REST API (start of B4)

- Built `services/sap_sync/connection.py` and `check.py`, `SUPABASE_URL`, `PUBLISHABLE_KEY` and
  `SUPABASE_SCHEMA` in `settings.py` and `.env.example`, and a startup line in `main.py`'s
  lifespan. The API logs one console line saying whether the replica is connected; a failed check
  never stops the API. `uv run python -m app.services.sap_sync.check` prints the full per-table
  report and compares each table's column names with `data/sap/spec`. Tests:
  `tests/services/test_sap_connection.py` (fake HTTP server, no network).
- **Choice (flagged for review):** the replica is read through Supabase's REST API with the
  publishable key (sent in the `apikey` header only; it is not a JWT), not through a Postgres
  connection string, because the publishable key is what exists. The key is never logged or printed;
  logs hold the host, table names and counts only.
- **Found (after the project owner added a read policy for the anon role):** 30 of 30 SAP tables
  are readable with the publishable key, 100 rows each (3,000 in all), in schema `public` (the only
  schema the API exposes besides `graphql_public`), under the lower-case names the specs use.
  Every column matches the specs (no extra, no other missing, no odd types, `VDBOBEPP` included)
  except the SAP client column (`mandt`, `client` or `rclnt`), which 29 tables lack: the replica
  was taken from one SAP client. The key columns are unique and non-null in all 30 tables without
  it. **Choice to make (flagged for review):** the loader supplies the client itself, so
  `sap.*.mandt` and `loan_source_links.sap_client` need a value; the PDF's samples use `100`, but
  the replica does not say, so it is an assumption until the owner confirms the client.
- **Copy step built and run** (`services/sap_sync/loader.py`, `load.py`;
  `uv run python -m app.services.sap_sync.load [TABLE ...]`). All 30 tables, 3,000 rows, copied
  into schema `sap` of the dev database (`alembic upgrade head` first; the dev database was at
  0009). Each table is one transaction (a failure leaves it untouched) and one
  `integration_events` row whose id carries a hash of the rows read, so a rerun with unchanged data
  copies nothing (checked: 0 copied, 30 unchanged). Types: dates and times converted, amounts exact
  `Decimal` (JSON parsed with `parse_float=Decimal`, not float), text and zero-padded codes kept as
  text. The client column is filled with `SAP_CLIENT` (default `100`, confirmed by Abhay
  2026-11-30; the replica does not hold it). The copy only adds and updates: a row deleted at the
  source stays in `sap` until removed on purpose. Tests: `tests/db/test_sap_loader.py` (fake REST
  server), `tests/db/test_sap_write_isolation.py` (only `sap_sync` may write schema `sap`).
- **Joins checked on the copied data (counts):** every `vdarl.rdarnehm` and `vdgpo.partnr` is in
  `but000` (100/100); `vdbepp`, `vdbeki`, `vdzv` and `vzzkoko` all reach `vdarl` through the contract
  number (100/100); `but020` reaches `adrc` and `vdbepi` reaches `vdbeki` (100/100). **Resolved the
  PDF's open question:** `vdgpo.sobjekt` equals `vdarl.ranl` (100/100), not `vdarl.sobjekt` (0/100),
  so a loan's partners are found through the contract number. The replica holds 100 loans with 100
  distinct main borrowers.

### 2026-11-29, SAP replica and common mortgage layer: A1 (the `sap` schema)

- Built: migration 0010 creates the empty `sap` Postgres schema. `app/db/base.py` gains `SapBase`
  (metadata for schema `sap`); `app/db/migrations/env.py` now compares both metadata objects with
  `include_schemas` and ignores any other schema. `tests/db/test_migration.py` has a `SAP_TABLES`
  set next to `D1_TABLES`. The order of work: the SAP FS-CML tables, then the common
  layer (parties, loans, links), then changes to existing tables, then reconciliation.
- A2 (migration 0011): the seven business partner tables (`but000`, `but020`, `adrc`, `but100`,
  `but0bk`, `bp001`, `bp1010`). The pipeline for every SAP group: a spec per table in
  `data/sap/spec/*.spec` (read by `app/db/sap_spec.py`), `backend/scripts/gen_sap_tables.py` writes
  the model (`app/db/models/sap_*.py`, built with `models/_sap.py`) and the migration, and
  `tests/db/test_sap_tables.py` compares the database with the specs. `test_reset_demo` now reads
  the head revision from Alembic instead of a hard-coded number.
- A3 (migration 0012): `vdarl` (171 fields), `vdgpo` (22) and `vdzv` (26). `vdarl`'s key keeps all
  four parts (`mandt`, `bukrs`, `sarchiv`, `ranl`), so a loan is never identified by `ranl` alone.
  `sarchiv` is blank for live loans, so the loader must store an empty string, not NULL.
  `vdgpo.sobjekt` is `varchar(13)` but `vdarl.sobjekt` is `varchar(10)`: the join between them is
  kept loose (indexes, no foreign key), as the data model says to confirm how the key is built.
- A4 (migration 0013): `vzzkoko` (81 fields), `vzzkopo` (112) and `vzzkopa` (20). The data model
  lists the key fields of `vzzkopo` and `vzzkopa` but not their order, so the primary keys here
  run from the header key down (`mandt, bukrs, sanlf, rkey1, [rkey2, rkey3,] dguel_kk, nlfd_ang`,
  then the item parts): a header's items are one index range. **Choice (flagged for review):**
  key order only; the key columns themselves are as the data model lists them.
- A5 (migration 0014): `vdbobepp` (10 fields), `vdbepp` (182), `vdbeki` (49), `vdbepi` (157) and
  `vdausz` (61). **Stand-in:** the data model only lists ten assumed fields for `vdbobepp` and
  keys it by `rbo` alone; replace the spec when the replica's real structure is checked (spec,
  regenerate, new migration if it is already merged). `vdbeki.ranl` and `vdbepp`'s document
  references (`ruzbel`, `rzebel`) are indexed, not keyed: the exact link from planned records to
  posted documents is one the data model asks to confirm.
- A6 (migration 0015): `tzpa` (53 fields), `tzpab` (72), `tzc37` (21) and `tzb0a` (42). The data
  model's README gives 43 for `tzb0a`, but its listing has 42 fields plus the `.INCLU-AP` marker
  row; the spec follows the listing. The three flow types and the status numbers in the data
  model's samples are placeholders, so no code may rely on them. Keys are the ones the catalog
  names (`tzpa`: mandt, gsart; `tzpab`: mandt, bukrs, gsart; `tzc37` adds statu; `tzb0a`:
  mandt, rantyp, sbewart).
- A7 (migration 0016): `t001`, `ska1`, `skb1`, `t012`, `t012k`, `bkpf`, `bseg`, `acdoca`. The data
  model lists only the key and loan-relevant fields of these standard tables (not a full
  dictionary listing), so these eight carry just those fields; add columns to the spec if the
  replica holds more that the copilot needs. **That completes the SAP schema: 30 tables** (the
  data model's README says 29; its catalog lists 30).
- B1 (migration 0017): `tenants`, `parties`, `party_identifiers`, `party_addresses`. **Choices not
  in the comparison doc (flagged for review):** `tenants` exists so `tenant_id` has a table to
  point at; `party_identifiers` has a `scope` column (the SAP client) in its unique key, because
  an SAP partner number is only unique inside its client; foreign keys to parties are RESTRICT.
  Migrations from here on name their enum CHECKs with `op.f(...)`: `env.py` now passes a list of
  metadata to Alembic, which cannot read a naming convention from a list.
- B2 (migration 0018): `loans`, `loan_parties`, `loan_source_links`, `loan_financial_snapshots`,
  `case_loans`, `case_participants`. **Choices not in the comparison doc (flagged for review):**
  `loans` itself (its ER diagram uses it but its table list omits it); `sarchiv` in the SAP key of
  `loan_source_links`; `loan_financial_snapshots.amount` is `NUMERIC(14,2)` (the project's money
  type), not the doc's `NUMERIC(20,6)`, and `financial_type` is a closed list so a bare "amount"
  has no meaning; `case_participants.position` keeps the order of the old `borrower_names`.
  `cases.borrower_names` and `loan_records` are untouched until later steps.
- B3 (migration 0019): `document_source_links`, `integration_events`, `reconciliation_results`.
  **Choices not in the comparison doc (flagged for review):** `reconciliation_results` also has
  `calculation_id` (the calculation holding the working, rule 1), `evidence` (rule 2) and
  `review_reason`, and refuses `resolved`/`rejected` without a reviewer, a time and a reason;
  `integration_events.error` holds the failure message (no document text).
- C1 (migration 0020 and `services/case_participants.py`): `parties` and `case_participants` now
  follow `cases.borrower_names`. The migration backfills existing cases; `set_profile` keeps them
  in step on every save. **Choice (flagged for review): expand only.** The JSONB column is still
  what the API and the ~40 readers use, so nothing visible changes; dropping it is a later step
  once the readers move. Parties are not merged across cases (a name is not proof of a person),
  and a party SAP knows (it has an identifier) is never deleted when its name leaves a case.
- C2 (migration 0021): `conditions` is now `review_conditions` (table, constraints and index;
  model `Condition` is `ReviewCondition`). Database only: the API, the contract and the frontend
  still say `conditions`. **Fix found on the way:** Alembic reads the naming convention from
  `target_metadata`, and A1 had made that a plain list, so every older migration's enum CHECK
  (0001 to 0009) would have lost its `ck_<table>_` name on a fresh database. `env.py` now passes
  a list subclass that carries the convention, and `test_every_check_constraint_is_named_after_its_table`
  fails without it.
- C3 (migration 0022): `lender_view_calculations` holds `lender_views.calculation_ids` as rows
  with real foreign keys; existing views are backfilled in array order. **Choice (flagged for
  review): expand only.** Both writers (`recommendation_runs`, the seeded demo) fill the array and
  the table through `services/lender_views.link_calculations`; readers still use the array, which
  is dropped later. The doc's `guideline_questions` array is not built yet, so its junction comes
  with that table.
- C4 (migration 0023): `analysis_run_config_versions` links each run to the `config_versions`
  rows it used (one per kind, real foreign keys, RESTRICT so a used version is never deleted).
  **Choice (flagged for review): expand only, kept in step by a trigger** on `analysis_runs`
  rather than editing the eight places that set `config_versions`; entries that match no
  recorded file (the agents' settings have no hash) are not listed. The trigger and the JSONB go
  together later, when the services write this table themselves.
- C5 (migration 0024): `flags` gets `document_id`, `field_id` and `run_id` as real foreign keys
  (CASCADE), backfilled where the row still exists; `entity_type` and `entity_id` stay. The
  analysis checks (`asset_check`, `budget_check`, `credit_check`, `income_check`) use a derived
  `entity_id` that is no row, so they fill `run_id` from their evidence. `flags.raise_flag` is the
  one place flags are made. A CHECK keeps a filled column in agreement with `entity_type`.
- C6 (migration 0025): `currency_code` (three capital letters, default `USD`) on `budget_lines`,
  `income_components`, `lender_views`, `loan_records`, `loan_scenarios`, `obligations`,
  `tradelines` and `transactions`; existing rows are USD. **Choice (flagged for review):** the
  default is USD because the demo and every existing row are US dollars; a test finds money
  columns in the real schema so a new one cannot miss its currency. Services do not set it yet.
- C7 (no migration, `tests/db/test_status_columns.py`): the comparison doc asks for CHECKs on
  free-text status and type columns. Almost every closed set already uses `enum_type`; what is
  left as text is left on purpose (document types are administrator-managed configuration, as
  `enums.DocumentType` says; `cases.status` and `flags.feature` are documented as free-form;
  audit rows must never be refused over a label; bureaus, tradeline statuses and budget categories
  come from documents or configuration; source-system names are per integration). **Choice
  (flagged for review):** rather than invent CHECKs, a test requires every status, type, kind or
  role column to have one or to be on an allow-list with its reason, so a new one cannot slip in.
- C9 (migration 0026): 16 foreign key columns had no index (`calculations.case_id`,
  `tradelines.document_id`, `findings.flag_id` ...), so cascades and "everything for this case"
  scanned the child. They are indexed now. **Choice (flagged for review):** the 19 "who did it"
  columns pointing at `users` (`created_by`, `updated_by`, `decided_by` ...) stay unindexed on
  purpose (users are never deleted, nobody filters by them); the rule is "the first column of
  every foreign key leads an index", enforced by `tests/db/test_foreign_key_indexes.py`.
- C12 (migration 0027): `loan_records.common_loan_id` (nullable FK to `loans`, RESTRICT) and a
  new source value `sap_replica`. The existing text column `loan_id` keeps its meaning (the
  servicer's loan number), which is why the new column is not called `loan_id`. Existing rows
  stay `synthetic` with no link. Nothing writes `sap_replica` yet (D2).
- C13 (migration 0028): comments only. `transactions` (bank statement lines read from borrower
  documents) says it is not SAP's loan transaction data (`sap.vdbepp`, `sap.vdbepi`), and
  `review_conditions` says it is not SAP's contractual conditions (`sap.vzzko*`). The comparison
  doc says to keep `transactions` named as it is, so nothing is renamed.
- C11 (migration 0029): `documents.s3_key` is now unique. **Departure from the comparison doc
  (flagged for review):** the doc suggests a uniqueness rule against duplicate documents, but the
  Document Intelligence design accepts a repeated file and flags it ("Keep it anyway?", DI-W206),
  and the model says so ("Not unique"). So `(case_id, sha256)` stays non-unique, and what is
  unique is the storage identity, which every upload already gets fresh.
- C10 (migration 0030): `cases.tenant_id` is a real foreign key to `tenants`, and 19 tables with a
  `case_id` carry `tenant_id` too (nullable, indexed, RESTRICT, backfilled from the case), filled
  on insert by a trigger so no service changed. `audit_events` is left out (append-only; its
  tenant follows from its case); tables reached through a parent are scoped through it.
  `test_constraints` no longer says a tenant is "a plain uuid with no foreign key": that was the
  old design, changed at your request. **Not done:** Row-Level Security policies (D3) and moving
  a case to another tenant (its rows would have to move with it).
- C8 (migration 0031): optional provenance columns (`source_system`, `source_table`,
  `source_record_key`, `verified_at`, `verified_by`, `confidence_score`, `record_version`) on
  `fields`, `transactions`, `income_components`, `obligations`, `credit_scores`, `tradelines`,
  `credit_inquiries` and `loan_records`, through `models/_provenance.ProvenanceMixin`. **Honest
  note (flagged for review):** nothing fills them yet; they are the place the SAP sync and the
  review screens will write. `verified_by` and `verified_at` come as a pair and mean a person
  looked, not that anything was decided. `verified_by` joins the "who did it" columns exempt from
  the foreign key index rule.
- D1 (`services/reconciliation.py`, `tests/golden/test_reconciliation_golden.py`,
  `tests/db/test_reconciliation_service.py`): compares an SAP figure with a copilot figure in
  `Decimal`, stores `{value, working}` with both original values, the evidence (SAP record key,
  document line ids) and the settings version used, and keeps history (changed values add a row,
  the old one stays). A person's review records who, when and why. **Choices (flagged for
  review):** the tolerance reuses the existing cross-document settings (`tolerance_absolute`
  1.00 and `tolerance_relative` 0.5%, both illustrative) instead of adding a new threshold; figures
  in different currencies or as of different dates are not compared and stay `pending` with the
  reason; `calculation_id` is left for a caller that has an analysis run (the working is stored in
  `difference_details` either way). **Not built:** an API route or screen for it (the contract is
  Arindam's; propose one in `docs/contract-proposal-d4.md` when the screen is wanted).
- **Choice not in the data model (flagged for review):** CURR and DEC columns are an unconstrained
  `numeric`, because the data model gives lengths but not decimals. Tighten to `NUMERIC(p,s)`
  once the replica's real column definitions are checked (plan risk 1).
- **Decision (from Abhay, 2026-11-29):** the whole program goes in one branch and one PR
  (`feat/abhay/sap-schema-mapping`), as a series of small commits that each pass CI. This departs
  from CLAUDE.md's "a DB migration goes in its own small PR, merged first". Status: Decision.
- **Needs from others:** migration number 0010 is taken here. `docs/handover-abhay.md` expected
  Arindam's guideline tables to be 0010; whichever lands second renumbers.

### 2026-11-24, D6 C6 to C8: review, guidelines, hardship reading and budget

- Built: condition review and sign-off (`services/review_conditions.py`), the waterfall override
  (`services/waterfall_status.py` is the one status rule the rules engine will share), the audit
  endpoint, read-only guideline routers, `services/report_writer.py`, the hardship reading job and
  confirmations (`services/hardship.py`), and the budget (`services/budget.py`, pure, and
  `budget_runs.py`). Golden tests: `tests/golden/test_budget_golden.py` against Angela's scenario.
- **Stand-ins (new):** (1) the seeded reports and waterfall above (A6); (2) **guideline passages**:
  eleven invented illustrative passages in `app/db/demo/guideline_passages.json`, behind a
  `PassageStore` protocol, until Arindam's index loads real ones (the guideline tables, migration
  0009, wait for his embedding size); (3) **passage IDs** are my provisional scheme
  (`sample-investor-a-v1.repayment-plan.1`, no `#` so they fit a URL path); (4) the hardship reading
  uses a `HardshipReader` protocol: the real one wraps `read_hardship_letter` (needs a working
  provider, A1), tests use a stub that returns his worked example.
- **Choices not in the Feature Design (flagged for review):** the observed amount of a budget line is
  the debits of the latest statement month that has one in that line, so housing 1,720.00 comes from
  July; a stated expense with no matching budget line rolls into "Other"; an adjustment replaces the
  observed amount on the observed basis and the statements' amount stays beside it; a hours-against-pay
  limit of 5 points (`pay_vs_hours_points`, illustrative) because the Feature Design shows the check
  without one; the confirmation is stored in the item's own JSON so no migration is needed; "add your
  own condition" is `POST .../conditions`; a sign-off with undecided conditions is allowed and reports
  how many were undecided; a change after a sign-off puts the report back in review, and the earlier
  sign-off stays.
- **Wording:** the Feature Design's final-terms line says "approved method"; rule 3 forbids the word,
  so it reads "the investor's own method".
- **Needs from others:** the application's expense, income and ticked-reason rows and the mortgage
  statement's `regular_monthly_payment` and `past_due_amount` must be emitted by Arindam's reader
  (field names in `docs/contract-proposal-d4.md` section 7). Until then the demo with the rule-based
  reader shows the budget as "cannot compute". The `thresholds.yaml` version was 2026-11-24.1 then (2026-11-24.2 after the credit settings).
- Contract YAML for all of it: `docs/contract-proposal-d4.md` sections 6 and 7. `contracts/` untouched.

### 2026-11-23, D6 C5: asset and liability run and API

- Built `services/asset_runs.py` (run, worker job, stored view, a person's changes, `what_if`),
  `api/routers/asset_liability.py` (`PUT` and `GET loan-scenario`, `POST asset-liability`, `GET
  .../latest`, `PATCH` a transaction, `PATCH` an obligation) and `tests/db/test_asset_api.py`.
- A change recalculates at once with no model call, keeps the system's answer (`original_category`,
  `original_counts_toward_dti`), and writes an audit event with the reason. A person's include or
  exclude of a debt is carried into later runs by creditor name.
- Choices not in the Feature Design (flagged for review): the two PATCH paths; the pay-date
  projection uses the middle of the configured frequency range (14 days for biweekly); labels belong
  to the statement line, so a new run never relabels a line a person changed.
- Stand-ins unchanged: the fake labeller (A5) and the seeded credit-report tradelines in tests (the
  live demo shows 658.00 and DTI 44.11% until the `credit_report` schema lands).
- The integration test found the fake labeller naming the rent payee "Oakmont Apartments Rent"; its
  payee rules now drop "rent", so the debt matches the credit report's name.
- Contract YAML for all of it is in `docs/contract-proposal-d4.md` section 5; `contracts/` untouched.

### 2026-11-23, D6 C4: asset analysis core

- Built `services/assets.py` (pure: payroll match, large deposits, recurring debts, credit-report
  reconciliation, assets, shortfall, front-end ratio, DTI, LTV, what-if), `services/loan_scenarios.py`
  and `services/transaction_labels.py`, with golden tests against Daniel's scenario `expected` block.
- Stand-in: the fake labeller (A5). Daniel's golden obligations of 693.00 need the credit-report
  tradelines; the golden test seeds them from the scenario, and a live demo shows bank-only 658.00
  until Arindam's `credit_report` schema lands.

### 2026-11-23, later: Bedrock re-checked with the models the platform engineer named

- Sonnet 4.6 and Haiku 4.5 (full id) answer through bedrock-runtime. Mantle is still denied (X1, D4).
- Trial with the adapter's client swapped in memory only, no repo file edited: on both models the
  smoke, classify, extract, label, hardship and explain checks ran. Haiku 4.5 needs `effort` left
  out (D5) and then passed all six, extract in 4.5 s; Sonnet 4.6 passed five and its explain check
  reported "unverified figure" (the figure guardrail doing its job), and its extract took 126 s.
- Not swapped in yet: A1 to A3 stay Open until the adapter question (D4) is settled.
- The platform engineer's follow-up said to use the complete Haiku id
  `global.anthropic.claude-haiku-4-5-20251001-v1:0`. That is the id already in use and it works on
  bedrock-runtime (checked 08:24 UTC); on Mantle it is still denied. So it confirms the working id
  but does not unblock Mantle.
- Adapter changed at Abhay's request (D4), so this is now the path the app uses. This edited a file in
  Arindam's folder; see "Changes we made in other people's folders".

### 2026-11-23 (D5 tasks, branch `feat/abhay/frontend-unblock`)

- Built CORS, the page-image link, the `hardship_profiles` table (migration 0006) with the read side
  and Angela's seeded profile, `make reset-demo`, and Tesseract OCR. Added tests for the whole broken
  set. Merged main (PR #10 and Amogh's #8) before committing.
- Stand-ins created: A1 (fake reader for the demo), A2 (seeded hardship profile), A3 (explanations
  not generated, unchanged), A4 (contract YAML proposed, not merged).
- Found: the demo with the fake reader shows overtime 444.02 and bonus 228.74, not 444.41 and 228.34
  (see A1). Not a bug; the fake reader has no year-to-date per line.
- Found: the Bedrock smoke command fails on a blank `AWS_PROFILE=` before reaching AWS (D3), and
  Bedrock itself refuses invocation (X1).
- Not run through the screens: the demo flow was checked through the real API in a scratch walkthrough
  with the fake reader and in-memory S3, because the frontend is still on mocks (M1).

### 2026-11-24, D7 C10: rules engine, lender view, recommendation endpoints

- Built `config/rule_sets/sample_investor_a_v1.yaml` (version 1, `illustrative`, every setting labelled
  with its source, numbers as quoted strings so they stay exact), `services/rules_config.py`,
  `services/rules_engine.py` (pure) and `services/recommendation_runs.py`. `POST
  /cases/{id}/lm-recommendation` queues a job; the worker applies the rules (no model) and stores a
  new `lm_recommendation` run: the waterfall, the lender view and every figure with its working.
  `run_recommendation_rules(session, case_id)` is the function for Arindam's graph step 4.
- Golden (`tests/golden/test_rules_golden.py`, from the scenario `expected` block): repayment plan,
  forbearance and deferral not met, modification met (target payment 1,470.00 below 1,720.00), short
  sale and deed-in-lieu not reached; claim 217,560.00, net recovery 201,250.00, loss 16,310.00,
  modification cost 13,893.00, advantage 2,417.00. Changing a setting changes the result (a test).
- Rules read the hardship duration and intent only once a person confirmed them; otherwise the
  condition is `needs_confirmation`. The "no earlier option met" condition now waits (needs
  confirmation or not evaluable) while an earlier option is undecided, instead of reading as met.
- Overrides carry to a new run by condition id with the rules' status beside them; one the rules have
  caught up with is dropped. Sign-off of the recommendation needs a report on the newest run (409
  `no_report`), because the rules alone write none and an older run's report would not describe the
  waterfall on screen. A rules-only report would need a new `reports.source` value (a migration).
- Stand-ins: see A7. Angela's simulated loan record is new demo data (`loan_records`, synthetic).

### 2026-11-24, D7 C11: credit report analysis (Feature 4 kept)

- No decision to cut Feature 4 was recorded, and cutting it costs Daniel's 44.70% demo, so it is
  built (the schema doc and the plan call it P1). Say if it should be cut instead; the code is
  self-contained (migration 0009, `credit.py`, `credit_runs.py`, one router).
- Built `services/credit.py` (representative score, utilization per account and in total, late
  payments by severity and the months since the last, inquiry matching, derogatory list, payments by
  account type, flags and a template summary), migration 0009 (`credit_scores`, `tradelines`,
  `credit_inquiries`), `credit_runs.py`, `POST/GET /cases/{id}/credit-analysis`, and the settings in
  `thresholds.yaml` (version 2026-11-24.2: lookback 24 months, inquiry window 120 days, match within
  30 days, utilization review level 30%).
- Golden (`tests/golden/test_credit_golden.py`, from the scenario `expected` block): representative
  score 705, Northgate 36.75%, total revolving 28.00%, one 30-day late payment 19 months before the
  report, payments 693.00, Harbor Retail matched and Orion Mortgage unmatched.
- Stand-in: see A8. The credit report's fields beyond the tradeline creditor, type, balance, limit and
  payment are new names that Arindam's schema must emit.

### 2026-11-24, D7 C12: API integration tests and the two demo stories

- `tests/db/test_endpoint_matrix.py` holds every endpoint (42, taken from the OpenAPI the app
  serves, so a new one cannot be added without a row) to the same four rules: no token is a 401, a
  role that may not act is a 403 (the administrator among them where the action is a person's), the
  other pillar's case is a 404 that says "Case not found", and a body no schema accepts is a 422. A
  last test fails if an endpoint has no success test that names its path.
- `tests/db/test_demo_stories.py` runs both stories through the HTTP API only, upload to sign-off
  (the workers run in-process; the model, Arindam's hardship reading, the labeller and the agents'
  report are the stand-ins). Daniel: income, completeness, loan scenario, assets 9,226.32, shortfall
  27,273.68, obligations 693.00, DTI 44.70%, credit analysis (705, 36.75%, 28.00%), five conditions
  accepted and one rejected with a reason, sign-off. Angela: hardship reading, budget, the rules
  before and after her confirmations, the override, sign-off.
- The rule-based reader (A1) now also reads the pay stub's printed pay frequency, the credit report,
  the mortgage statement and the mortgage assistance application (all generated, printed values only,
  never guessed), so a demo with `--fake-reader` shows the budget, the credit analysis and DTI 44.70%
  instead of "cannot compute". Still not read: the hardship letter (the hardship task reads it) and
  the W-2/1040 beyond their titles. Every extraction run still records `provider: fake`.

### 2026-11-24, D7 C13: README and hand-over

- README: "Run the demo" is now five steps from the real Makefile targets, measured from a fresh clone
  (clone 2 s, `uv sync` 13 s warm, `make data` 7 s, `reset-demo` without `--upload` 30 s against a
  scratch database). `make` is not installed on this Windows machine, so the underlying commands were
  run; the Docker steps and `reset-demo --upload` (needs S3) were not timed. New sections for Features
  3, 4, 7 and 8, review and audit, and the API tests.
- `docs/handover-abhay.md`: how to run and test each module, the stand-ins, the decisions made
  without asking, how to split the PRs, and the open items written out as GitHub issues to paste (the
  `gh` command is not installed here, so none were opened).
- Changes made in other people's folders on D7: none.

### 2026-12-01: Underwriting copilot starts empty

- `reset_demo` no longer seeds Daniel's hand-written underwriting report, so the Underwriting copilot
  screen shows "No underwriting report yet" until the agents run. The sample file and
  `seed_underwriting_report` stay as a test fixture. Angela's seeded recommendation is unchanged.
  Not done: a database seeded before this change still holds the old sample row (a `make reset-demo`
  clears it).

### 2026-12-03: loss mitigation pipeline, ground work (feature 002)

- **Seed:** a second loss mitigation user, `lm_reviewer` ("Demo Loss Mitigation Reviewer", role
  `loss_mitigation`; renamed 2026-12-06), so a second review can be recorded by a different person. A demo stand-in: real
  user management is not built.
- **Synthetic data:** Angela Whitfield gains a pay stub for 1 to 15 September 2026, so her September
  stubs cover 30 days and her checklist leaves one missing item, the August bank statement
  (Feature Design 9.8). The scenario version is `2026-12-03.1`; her case now has nine documents. A
  database or rendered folder made before this needs `make data` and `make reset-demo`.

### 2026-12-03: compliance clock (feature 002, tasks T080 to T093)

- **Illustrative settings:** `backend/config/timing_rules.yaml` holds three timing rules read from the
  loaded Regulation X paraphrase, a 3 day "due soon" lead time (chosen for the demo) and our own
  choice that the acknowledgment item holds the release of the borrower status update. Holiday dates
  were copied from the opm.gov federal holiday list on 2026-12-03 (2026 and 2027). Real rules and
  holds need compliance.
- **Mock:** `frontend/src/mocks/clock.ts` stands in for the three compliance clock endpoints in demo
  mode. It computes nothing: it holds worked dates for the demo's own sample values only.
- **Not tried:** the clock screens have not been tried against a running backend.

### 2026-12-03: loss mitigation pipeline, stages and screens (feature 002, tasks T013 to T035)

- **Mock:** `frontend/src/mocks/pipeline.ts` (with the pipeline parts of `mocks/store.ts`) stands in
  for the three `lm-pipeline` endpoints in demo mode. It walks the same stages, pause and resume, and
  marks research and report out of date after an override, but runs nothing and works nothing out. Its
  event log holds only the start request and stage outcomes. Set `NEXT_PUBLIC_USE_MOCKS=false` to use
  the real endpoints.
- **Behaviour changes:** the loss mitigation rules now need a loan record naming an investor with a
  configured rule set (409 `no_loan_record` or `no_rule_set`); a person's checklist override carries
  to a new checklist run while the computed status is unchanged; an out-of-date recommendation report
  cannot be signed off (409 `out_of_date`).
- **Not tried:** the pipeline has run with fake reader, labeller and model only, and the Pipeline
  screen has not been tried against a running backend.


### 2026-12-03: second review (feature 002, tasks T094 to T102)

- Migration 0039 adds `stage`, `outcome`, `basis_fingerprint` and `second_reasons` to `sign_offs`.
  Loss mitigation sign-offs recorded before it name no waterfall, so they show as earlier.
- The triggers are in `config/lm_pipeline.yaml` (`second_review`, illustrative).
- Stand-ins: the second reviewer is the seeded demo user `lm_reviewer`. The frontend mock has one
  signed-in person, so it shows "waiting for a second reviewer" and refuses both the second review
  and the return; those steps need the real backend.
- Locked while a second review is outstanding (first reviewer only): the actions listed in
  `specs/002-lm-agent-pipeline/contracts/http-api.md` "Phase 6". The underwriting analyses are not
  locked: no loss mitigation result, report or draft reads them.

### 2026-12-03: loss mitigation pipeline, what the demo stands in for (feature 002, close)

- **Second reviewer:** the seeded demo user `lm_reviewer`; real user management is not built.
- **Loan record:** Angela's loan facts and investor are a simulated servicing record, seeded from the
  synthetic scenario.
- **Timing rules and holds:** `config/timing_rules.yaml` is illustrative (three rules from the loaded
  Regulation X paraphrase; the hold and the lead time are our own choices).
- **Templates:** the three drafts in `config/templates/lm/` and the phrase lists in
  `config/communications.yaml` are sample wording; real ones come from compliance.
- **SAP limits (research R21):** a loan record built from the SAP replica holds no investor, so no rule
  set is selected and the pipeline stops there. Mapping it properly is separate work.

### 2026-12-04: the reset seeds no sample results

- **Removed from the app:** the seeded hardship profile (A2) and the seeded recommendation (A6). The
  reset now leaves the users, cases, profiles and loan record (and the uploaded documents); every
  profile, budget, waterfall and report comes from a run. The hand-written samples moved to
  `backend/tests/samples/`, where only tests store them.
- **Still a stand-in:** Angela's simulated loan record, seeded as before.
- **For Amogh:** a comment in `frontend/src/lib/copilot-real-sample.ts` still gives the old path of
  the sample files.

### 2026-12-06: the role `lm_specialist` is now `loss_mitigation`

- **Roles:** `underwriter` and `loss_mitigation` work cases; `admin` stays read only. The seeded
  usernames are unchanged (`underwriter`, `lm_specialist`, `lm_reviewer`, `admin`) because the seeded
  user IDs come from them; only the role value changed. Migration `0040` rewrites `users.role` and
  `sign_offs.role` and their CHECK constraints. `audit_events.role` is append-only, so old rows keep
  `lm_specialist`; the frontend labels both. Tokens issued before this are refused (401): sign in again.
- **Settings:** `APP_ENV=production` refuses to start with a `JWT_SECRET` under 32 characters or
  `change-me`, or the default `DEMO_PASSWORD`. The default `dev` keeps the demo values working.
- **Still a stand-in:** the seeded demo users and the HS256 token stand in for Cognito (same claims).
  No refresh token, logout revocation or user management.
- **For Amogh:** `frontend/src` was edited for the rename (`lib/session.ts`, mocks, tests); the
  demo-user buttons now carry a plain `string` username, not a `Role`.

### 2026-12-06: LangSmith tracing

- **What:** `app/llm/tracing.py`. Each gateway call (`run`, `step`) is one named step (`llm.<task>`)
  with its prompt id, result and token counts; the Anthropic and Bedrock client is wrapped so each
  provider call is a child run (`llm.provider_call`); the LangChain adapters and both LangGraph
  graphs trace themselves, with the case ID as a tag (not as config metadata: the checkpoint saver stores that, which broke re-runs). Started from the API and the
  worker (`configure_tracing`). Off unless `LANGSMITH_TRACING=true`; tests force it off
  (`tests/conftest.py`), so no test sends a trace.
- **Where traces go:** by agent, not by project: `LANGSMITH_AGENT_ID=mortgage`,
  `LANGSMITH_AGENT_ENVIRONMENT=local` (the `mortgage-local` environment), endpoint
  `https://api.smith.langchain.com`. A stray `LANGSMITH_PROJECT`, `LANGCHAIN_PROJECT` or
  `LANGCHAIN_SESSION` is removed at start-up when an agent ID is set. The key lives only in the
  git-ignored `.env`; `.env.example` holds placeholders.
- **Decision, 2026-12-06:** traces carry full prompts and answers, so borrower document text (synthetic
  in the demo) leaves the machine for LangSmith. This is a deliberate exception to "logs hold IDs, task
  names and token counts, never document text" (CLAUDE.md), which still governs our own logs. For any
  real borrower data set `LANGSMITH_HIDE_INPUTS=true` and `LANGSMITH_HIDE_OUTPUTS=true`, or leave
  tracing off.
- **Not done:** `thread_id` grouping (the pipeline is not a chat), the LangSmith CLI (its installer pipes
  a remote script into `sh`), sampling.
- **Skills:** `langchain-skills` (the replacement for the deprecated `langsmith-skills`) is installed
  as a Claude Code plugin at user scope; its `langchain-agent-tracing` skill was the guide.

### 2026-12-07: personal loan review gaps (age limits, notes before Proceed, corrections, withdrawal)

- **Changed:** document age limits and ID expiry (BB-23 to BB-26), name and salary-in-account comparisons, other income
  only with recorded proof, notes on mismatches and "for review" results, conditions marked met, debts a consolidation
  loan pays off, staff corrections of answers, expiry of revised terms (BB-22), borrower withdrawal, one unfinished
  application of each kind. New table `file_notes` and column `application_versions.reason` (migration `0043`).
- **Still stand-ins:** the credit report is the synthetic bureau; employer, screening, existing borrowing and other
  income are checked outside the system and recorded as a typed note (no document attached); the age limits and 14 days
  are illustrative figures we chose.
- **Demo data:** `data/synthetic/barbados.py` now dates the demo documents relative to the day they are generated, so
  they stay within the age limits. Documents already uploaded to a database keep their old dates and will age out for
  applications submitted later.
- **For Amogh:** `frontend/` is edited for the new actions.

### 2026-12-08: policy lab (credit policy testing)

- **Changed:** new tables (migration `0045`), `app/services/policy_lab`, `app/agents/policy_lab`,
  `/lending/policy-lab` API, the Policy lab screens. See [policy-lab.md](policy-lab.md).
- **Stand-in, history:** past applications, decisions and repayment results are generated
  (`app/services/policy_lab/synthetic.py`, fixed seed). Replace by importing an anonymised CSV in the template's shape.
  The generator sits in `backend/` because the API container cannot see `data/synthetic`.
- **Stand-in, access:** the lab uses the underwriting review permission. Separate policy permissions are not added.
- **Checked with the real model:** reader, advisor, report and copilot, once each on synthetic data.
- **Not done:** copilot chats are not saved; no browser click-through.
- **For Amogh:** `frontend/` gained the Policy lab screens and a regenerated `api-types.ts`.

### 2026-12-09: policy lab review gaps

- **Built:** blocking and warning guards, booked terms judged as booked, earlier and later period, lab limits on
  experiments, scored AI evaluation, no tracing of imported rows, `policy.view`/`edit`/`review` for admin.
- **Stand-ins:** synthetic applications now 8,000, with loans booked at 60% of the request (invented). Lab limits in
  `policy_lab.yaml` are illustrative, not bank values. The permission stand-in of 8 Dec is gone.
- **Fixed after the evaluation:** the reader left numbers empty (now `policy-reader@2`); the copilot's word check
  removed sentences citing rule IDs; the copilot did not look up today's exception share, and called a list the
  person could not see "shown above"; the advisor was not told which period each result came from.
- **Model:** the policy reader now runs on Claude Sonnet 4.6 (steadier than Haiku 4.5 over five runs each).
- **Not done:** no browser click-through of the new review rules; the evaluation sheet has no ratings by a person.
- **For Amogh:** `frontend/` policy lab screens and `api-types.ts` changed.

### 2026-12-09: guideline corpus, Regulation X in full (branch `feat/abhay/guideline-graph-rag`)

- **Built:** passages can carry topics and links (`parent`, `overrides`, `implements`, `refers_to`,
  `supersedes`) and dates; `python -m app.rag.lint` checks them and reports coverage against the flags and
  checklist items (`config/rag_topics.yaml`, illustrative); 12 CFR 1024.35, .36, .39, .40 and .41 are now the eCFR
  text as of 2026-12-07, labelled `authoritative` (`python -m app.rag.ingest.ecfr`). The four paraphrased passages
  are gone. Corpus: 31 passages, now 84 (Regulation X is 57 of them).
- **IDs changed:** `reg-x-1024-41.c` no longer exists, because (c) is over 400 words and is split. The 30-day rule is
  `reg-x-1024-41.c.1`; `timing_rules.yaml` (now 2026-12-09.1), the evaluation questions and the tests follow. The
  loss mitigation checks accept any passage under `c.` as a read of "1024.41(c)". `b`, `d` to `j` keep their IDs.
- **Search got harder, not easier:** the real text repeats "complete loss mitigation application" in most passages, so
  plain-word search ranks the 30-day passage 9th for "How long does a servicer have to evaluate a complete
  application?", and "How soon must a servicer acknowledge..." finds nothing. Two evaluation questions and the
  tests that cite the five-day figure now use wording nearer to the regulation. The lay-wording gap is for the
  alias layer and search by meaning to close; it is measured in the pilot evaluation, not tuned away here.
- **Stand-in, to check:** the eCFR legal notice has not been checked by a person (it is an unofficial copy). Nothing
  here is legal advice. Open: the coverage report still lists 11 holes (assets, credit, hardship budget and three
  checklist items) that the next commit fills.
- **Not for Amogh:** `frontend/` mocks still cite old `reg-x-1024-41` paraphrase text; they are left as they are.

### 2026-12-10: guideline corpus, search settings and the Neo4j pilot (branch `feat/abhay/guideline-graph-rag`)

- **Search settings:** `rag.yaml` 2026-12-10.1 uses `passage_text: sentences` and `min_similarity: 0.30` (was `titled`,
  0.27), chosen from `--sweep` on the 84-passage corpus. Still illustrative and untuned: no setting passed every
  condition, and the reworded set is unreviewed.
- **Corpus:** 96 passages. New: `fnma-svc` (Servicing Guide D2-3.2-01, -02, -04, -06 and D2-3.3-01, -02) and six
  Selling Guide passages (B1-1-01, B1-1-03, B3-4.1-01, B3-5.3-04, -05, -07), each paraphrased from the live page read
  on 2026-12-10. The Sample Investor A loss mitigation passages now say which Servicing Guide passage they `implement`.
- **Stand-ins and gaps:** Freddie Mac: the Guide site did not load for the fetch tool (it needs a browser), so the
  user pasted Sections 9203.2 (repayment plans) and 9203.3 (forbearance plans), both effective 2026-11-16, and three
  FAQ answers from their browser on 2026-12-10, and `fhlmc-svc` is a paraphrase of those only (9203.2: 8 passages on
  repayment plans; 9203.3: forbearance, plus the post-forbearance payment deferral and Flex Modification
  solicitation). The user also pasted the Chapter 9204 workout options section (effective 2025-11-19; the pasted text shows no section
  number, so ids are `9204.a`-`9204.c`). Fetching Section 9203.4 (payment deferral) returned an empty page shell too, so the user pasted it as well
  (12 passages, ids `9203.4.a` to `9203.4.g`; its effective date was not in the pasted text). Modification, short sale
  and deed in lieu are not covered for Freddie Mac beyond the solicitation and authority passages (Chapters 9206 to
  9209 not read). Adding 9203.2 made plain keyword
  search answer "what follows a failed repayment plan" from Freddie text, so the linked-question example now names
  Fannie Mae to keep showing what the graph adds. Not read, so not written: overdrafts
  (AL-W102), credit alerts (CR-W105), hardship budget (HB-W101); they stay holes in `python -m app.rag.lint --coverage`.
  The workout hierarchy (F-2-10) exists on the site but its page was not read. The numbers in `fnma-sg.B3-3.1-02` (our
  pay stub paraphrase) may not match the live Guide, where B3-3.1-02 is titled "Tax Return and Transcript
  Documentation Requirements"; not checked, and the older paraphrases were not re-verified.
- **Pilot:** `data/sources/concepts.yaml` (13 concepts, illustrative) and `app/rag/concepts.py` rewrite an alias before
  searching; `app/rag/links.py` and `app/services/graph/` add linked passages after ranking, from memory or from a
  Neo4j copy (`neo4j:5-community` in `docker-compose.yml` and CI; `NEO4J_URI` unset means memory only). Prompt
  `answer@2` shows each added passage's relation. The agents' `search_passages` tool shows it too.
- **Neo4j loader:** first run against a live server on 2026-12-10 (108 passages then); the live round-trip test
  passes. `NEO4J_URI` unset still means memory only; CI starts a Neo4j service.
- **Evaluation (`python -m app.rag.evaluate --expansion [--with-meaning]`), 47 questions:**
  - Keyword search: any expected passage found 22/39 baseline, 25/39 with aliases, 22/39 graph only, 25/39 both; all
    expected passages found 19, 22, 20, 23; the three alias questions 0/3 then 3/3; the two linked questions (needing a
    second passage) 1/2 then 2/2 with the graph.
  - Hybrid (Titan): any found 31, 33, 31, 33 of 39; all found 26, 31, 27, 31. Passages whose overriding overlay passage
    was not shown ("override missed"): 4 baseline, 2 alias only, 1 graph only, 1 both.
  - **Not an improvement everywhere:** the aliases help most. The links fix the override and linked-passage cases but
    add up to 3 passages to nearly every answer (68 added across 47 questions), and they add passages to questions the
    corpus should not answer. Unsupported-question accuracy did not improve (5/8 hybrid in every setting).
  - **A leak to look at:** under hybrid search "What are the requirements for jumbo loans?" now returns the reserves
    passage `fnma-sg.B3-4.1-01` (keyword search returns nothing). It did not at 0.27 with `titled` text. The fixed
    no-support accuracy is 1/2. Two reworded "no support" questions (bankruptcy waiting period, late fee) are now partly
    covered by the new passages, so their labels are stale; the reworded set needs the review it was waiting for.
- **Test setup:** `tests/conftest.py` turns the alias and link steps off for tests that check ranking; the
  expansion tests build their own stores with them on.
- **For Amogh:** nothing in `frontend/`. Expanded passages arrive as ordinary passages; a "this overrides" badge would
  need a contract change and a screen change.

## 2026-12-10: case trail graph (why and impact), same branch

- **What:** a derived, read-only Neo4j copy of one case's evidence trail, and two questions over it. `trace why`
  (what a finding, flag, calculation, waterfall option, timing item or report rests on: document lines, calculations,
  passages, settings versions, agent run and prompt, then the sign-off and any outcome a person recorded) and
  `trace impact` (which cases and reports relied on a passage, rule set, prompt or policy pack; `--dangling` finds
  citations to passage ids that no longer exist). Spec of record: `docs/case-trail-graph.md`.
- **Built:** `app/services/graph/trace_{reader,builder,loader,queries,walk}.py`, `trace.py`, `rebuild.py --case /
  --all-cases`. Tests: `tests/graph/test_trace_{builder,queries,live}.py`, `tests/db/test_case_trail.py` (Angela's
  whole run). The rulebook loader's `MATCH (n) DETACH DELETE n` is now limited to the rulebook's labels, so a rulebook
  reload no longer deletes trails (test added).
- **Privacy:** ids, versions, timestamps and codes only; the reader selects named columns, the builder reads JSON
  through allow-lists. Tests check Angela's built graph for her name, her figures, free text and decision words.
- **Found on real data:** the demo LM-0001's stored timing items were computed under timing rules 2026-12-03.1 and
  cite `reg-x-1024-41.c`, a paragraph id the Regulation X load replaced with `.c.1`; `trace impact --dangling` reports
  it. A fresh clock computation under 2026-12-09.1 cites `.c.1`.
- **Stand-ins and limits:** passage text and version are not stored per run (impact finds "cited P", not "P as it
  read then"); loss mitigation has no outcome table so its trail ends at the sign-off; extraction runs are not in the
  graph; evidence that is not a link yet is counted as `skipped`; the copy has no tenant isolation; nothing rebuilds a
  case automatically. The demo database has few runs, so most demo cases show flags and documents; run the pipeline,
  then `rebuild --case LM-0001`.
- **For Amogh:** nothing in `frontend/` and no contract change. A screen or endpoint over this would need a contract PR.

## 2026-12-10: guideline assistant fixes found while testing in the browser

Four things found by asking real questions in the Guideline assistant, each with a test:

- **A quotation that is too long no longer removes the sentence.** It is dropped and the sentence
  stays (figures and citation are still checked). Before, the Freddie Mac answer to "what is
  repayment plan?" was removed for "quotation too long".
- **A borrower's name in the question no longer hides every passage.** With a case attached, the
  case's borrower names (and near misses such as "whitefield") are left out of the search only.
- **"eligible", "eligibility" and "qualify" are left out of the search.** The guides avoid the words
  (rule 3), so they only pulled in Regulation X passages that use them.
- **`answer@3`:** "is X eligible for a repayment plan" now gets what the passages require plus
  facts to check, never a verdict. `answer@2` is kept. Known limit: with a case that carries almost
  no facts (one line), the model can still answer "no supporting passage found".

Two database tests that had been skipped in the earlier full run were out of date and are updated:
the audit record's `search` now has `concepts` and `links`, and the top Regulation X passage for a
missing-document question is now `reg-x-1024-41.c.2.iv`.

Not a stand-in. No contract change.

## 2026-12-15: agents rebuilt on LangChain and LangGraph (branch `feat/abhay/agents-langgraph-layout`)

What changed (docs follow it: `backend/app/agents/README.md`, `architecture.md`, both TSDs, `agents-study-note.md`,
`pb-underwriting-agent-explained.md`, the underwriting and loss mitigation architecture notes): the three pillars'
agents are now `create_agent` agents with `@tool` tools; the Supervisor calls its sub-agents as tools; models come from
`app.llm.models.get_model(task)` (same `config/llm.yaml`, `init_chat_model`, Bedrock through the Converse API); everything
cross-cutting is one file, `app/agents/middleware.py`. CLAUDE.md rule 7 now lets `app/agents` import `langchain`,
`langchain_core` and `langgraph`; provider packages and `init_chat_model` stay in `app/llm`; every non-agent call still
uses `app.llm.gateway` (out of scope and unchanged: staff chat, policy lab chat, the communications drafter, the guideline
assistant). Old shared files are gone (`graph.py`, `state.py`, `workflow.py`, `subagents.py`, `tool_loop.py`,
`tools/base.py`); `lm.py`, `case_graph.py`, `personal_loan.py`, `pl_case.py`, `underwriting.py` moved into
`loss_mitigation/`, `personal_banking/` and `underwriting/`. New prompt versions: `supervisor@2`,
`guideline-researcher@2`, `whatif-analyst@2`, `critic@3`, `lm-supervisor@2`, `lm-guide-researcher@4`,
`regulation-researcher@2`, `lm-whatif-analyst@5`, `lm-critic@2`, `pl-supervisor@3`, `pl-researcher@3`,
`pl-whatif-analyst@2`, `pl-critic@4`. The older versions remain and no agent uses them.

### Stand-ins

- **Scripted chat model for tests.** Every agent test now replays scripted replies through `ScriptedChatModel`
  (`tests/agents/fakes.py`), handed out by `app.llm.models.model_override`. Two helpers script a whole pillar:
  `Team` (`tests/agents/uw_fakes.py`, underwriting) and `LmFake` (`tests/agents/lm_fakes.py`, loss mitigation). These replace the
  scripted `Gateway` and fake adapters. Real: the graph, tools, middleware, checks and database. Not real: the model's
  replies, and the way a provider reports usage and stop reasons (the fake supplies them). Swap: none planned; the
  live check is the provider smoke (`python -m app.llm.smoke`, which now also runs an agent tool-call check through
  `get_model`) and `pytest -m live`. Status: **Open** (a stand-in by design).
- **No provider other than Bedrock was run on this path.** Gemini, OpenAI and the Claude API had no keys, so
  `get_model` for them is built from the library's documentation and tested only with the fake. Status: **Open**.

### Behaviour changes, said plainly

1. **The Supervisor is an agent that calls tools.** Before, it returned a JSON plan, code cut it down and fanned the
   tasks out with `Send`, and code allowed one follow-up round when it found a gap. Now one Supervisor run calls the
   sub-agent tools (and a code-only `coverage` tool). The bounds moved into the tools: a task for an unknown finding or
   item is refused, so is a repeat, and so is a task over `graph.max_research_tasks` (`max_lm_research_tasks` for loss
   mitigation). If no sub-agent produced a checked result, code runs the default tasks. `graph.research_rounds` is no
   longer read. The run can spend more or fewer model calls than the fixed plan did, and the budgets in `agents.yaml` are
   untuned.
2. **Resume granularity.** Before, every research task was its own checkpoint. Now the supervisor phase is one graph
   node, so one checkpoint, and a failure part way through it reruns that phase. Sub-agents inside tools use no
   checkpointer.
3. **One conversation instead of two calls.** An agent used to run a tool phase and then make a second, separate
   schema-checked call that read a transcript of the tool results. Now it answers in the same conversation. When the step
   budget runs out, `ModelCalls` makes one last call with no tools bound that reads a transcript of the tool results (cut to
   `context.max_transcript_chars`), which reproduces the old answer turn; `usage.exhausted` records it.
4. **Bedrock through the Converse API.** The gateway used InvokeModel (`anthropic[bedrock]`); agents use
   `ChatBedrockConverse`. Verified live on Haiku 4.5 and, for the `effort` option, Sonnet 4.6. `effort` is not sent to
   Haiku 4.5 (it rejects it). A temperature of null is still never sent.
5. **`rules_what_if` ignores arguments it was not told about** that the model supplies, instead of rejecting the call.
6. **Test seam changed** (see stand-ins).

### What the gateway did that agents had to get back, and where it stands

| Gateway did | Now | Status |
|---|---|---|
| Claude API server-side fallback beta (`options.fallbacks`) | No LangChain wrapper, so agents cannot use it. Nothing in `config/llm.yaml` sets it | Lost for agents; no behaviour change today |
| Schema-constrained answer with one retry that feeds the validation error back | Provider structured output when the model supports it, else a tool call with the library's own retry switched off. `ModelCalls` catches a validation failure and asks once more with the field names and reasons (never the values), then raises `AgentModelError` | Rebuilt in `middleware.py` (read in the code; which tests cover the second ask was not checked) |
| Size of the history (a budget-cut transcript for the answer call) | No history trim was built. A tool result is cleaned and cut to `tools.max_result_chars` and the step budget bounds the number of turns, so history is bounded by `max_steps` x `max_result_chars`, not trimmed | Changed; revisit if a prompt grows |
| One checkpoint per research task | One checkpoint for the supervisor phase | Changed (behaviour change 2) |
| Bedrock InvokeModel | Converse API | Verified live (spike below) |
| Scripted `Gateway` test seam | `ScriptedChatModel` through `model_override` | Replaced (stand-ins) |

Rebuilt with the same behaviour, in `middleware.py`: errors that carry a class and status but never provider text, the
`app.llm.calls` log line (task, prompt id, provider, model, attempt, tokens, latency, tool names only), the token tally
for `agent_runs`, a reply cut off at `max_tokens` or refused treated as an error, the step budget and per-turn cap,
refused repeated calls, the `require_tool` reminder and the tool audit.

### Spike (2026-12-15, before the rebuild)

`init_chat_model("bedrock_converse")` with the project's inference profile worked for tool calling and for structured
output: both `ProviderStrategy` and `ToolStrategy` worked on Haiku 4.5. Haiku 4.5 rejects `effort`. An unknown model id
produced an error that did not echo the request text. Gemini, OpenAI and the Claude API were not tested (no keys).

The plan expected no contract change and no migration (`agent_runs` and `agent_tool_calls` keep their shape); this entry
does not check that against the diff. The rewritten agent tests are in `tests/agents/`.

### 2026-12-16: scores on live work (monitoring, phases 1 and 2)

- Each report, draft, chat answer and policy lab job is now one LangSmith trace tagged `work`, with four numbers on it
  from the code checks: `checks_removed`, `decision_wording`, `unverified_figures`, `agent_failed`
  (`app/agents/scores.py`). Numbers only; nothing is sent while tracing is off or inside `untraced()`.
- Checked once against LangSmith with a scripted trace: the four scores were read back. No real model run has been
  scored yet.
- Charts and alerts are set up by hand from `docs/monitoring.md`. Their thresholds are illustrative.
- **Not done:** extraction, hardship reading, income explanations and the guideline assistant are traced but not
  scored.

### 2026-12-16: AI quality judge and evaluations in CI (monitoring, phases 3 and 4)

- A judge (`quality-judge@1`, task `quality_judge`) grades a personal loan memo on three pass/fail criteria. It adds
  `judge_*` scores to the `pl_underwriting` experiment. Judging live memos is built but off
  (`live_sample_rate: "0"`), because **its grades have not been checked against a person**. The rating sheet for that
  is `data/evaluation/pl_memo_ratings.csv`; steps are in `docs/monitoring.md`.
- `.github/workflows/ai-eval.yml` runs the live tests and the experiment weekly and on demand, without blocking pull
  requests. CI traces use the `development` environment, since LangSmith has only four environment names.
  **It has not run on GitHub yet**: it needs to be on `main` and needs the secrets.
- Two faults in `pl_underwriting` found while rehearsing the workflow, both fixed: `sync` failed once the examples
  existed, and `sync` and `run` did not read `.env` when started on a host.
