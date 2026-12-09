# Implementation Plan: End-to-End Agentic Loss Mitigation Pipeline

**Branch**: `002-lm-agent-pipeline` (spec directory; suggested git branch `feat/abhay/lm-agents`) |
**Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/002-lm-agent-pipeline/spec.md`.
**Feature Design sections**: 7, 8, 9 and Shared page A, with 1 and 5 as inputs.

## Summary

A loss mitigation specialist starts one pipeline for a case. A code-driven case graph (LangGraph,
no model) runs the stages, pauses for the specialist to confirm four judgements, applies the
investor's rules in code and runs the report graph: a Supervisor, two researchers and a what-if
analyst with their own read-only tools, a Writer, a Critic and code guardrails. The specialist then
drafts communications, follows a compliance clock and records reviews, with a second reviewer where
configured. Out-of-date results are computed from input fingerprints, checkpoints survive a failed
job, and agents load short code-selected skills. Details: [research.md](research.md).

## Technical Context

**Language/Version**: Python as pinned in `backend/pyproject.toml`; TypeScript with Next.js 15 and
React 19 in `frontend/`

**Primary Dependencies**: FastAPI, SQLAlchemy (async), Alembic, Pydantic, LangGraph (>=1.2, already
used), arq worker, our `app.llm.gateway`. No new library

**Storage**: Postgres with pgvector; Redis for the job queue; S3 for documents

**Testing**: pytest (unit, `tests/db` against Postgres, `tests/golden`), fake gateway for agent
tests, `-m live` for real providers; vitest in `frontend/`

**Target Platform**: the existing local and demo deployment (Windows development machine)

**Project Type**: web application (backend API and worker, frontend)

**Performance Goals**: demo case from start to report in at most 5 minutes of automatic waiting
(SC-010); a stage and next action readable in one view (SC-009)

**Constraints**: only `app/llm` imports a provider SDK; `langgraph` only in `app/agents`; money and
ratios in `Decimal` with workings; append-only audit; row-level security on every new table; Bedrock
on Claude Haiku 4.5, which takes no `effort` option

**Scale/Scope**: a demo prototype: a handful of synthetic cases and three to four users; 55
functional requirements across six stories

No item is left as NEEDS CLARIFICATION.

## Constitution Check

*Checked before research and again after design (constitution 1.0.0).*

| Principle | How the design meets it | Before | After |
|---|---|---|---|
| I. Code does all arithmetic | Rules, lender view, what-if and timing dates in code with `{value, working}`; AI writes wording only | Pass | Pass |
| II. Every finding links to evidence | Tool outputs carry evidence IDs; report options carry passage IDs; drafts store each fact with its ref; timing items carry rule, passage and event IDs | Pass | Pass |
| III. People make every decision | Confirmation pause, human release and review; blocked wording checked in reports, drafts, templates and skills; no `/approve` endpoint | Pass | Pass |
| IV. No invented thresholds | All settings versioned and labelled in `backend/config`; timing periods cite loaded passages; holds labelled as our illustrative choice; skills may hold no digits | Pass | Pass, with the holiday list to be copied from the official source (R13) |
| V. Document text is data | New prompts say so; tool results go through `clean_text`; skills are repository text, separate from data | Pass | Pass |
| VI. Corrections never overwrite | New tables only add rows; corrections point at what they supersede | Pass | Pass |
| VII. Model access isolated | Every call through the gateway; our `Tool` class; case graph imports `langgraph` inside `app/agents` | Pass | Pass |
| VIII. Every change is tested | Tests first in every phase; golden figures unchanged | Pass | Pass |
| Constraint: departures need agreement | Spec records D1 to D7; research adds R13 holds, R16 and the extra demo pay stub. Agreed 2026-12-03 (recorded in spec.md) | Open | Pass |
| Constraint: contract and migration PRs first | Five migrations and six contract changes, each its own PR ahead of its phase | Pass | Pass |
| Folder owners | Abhay does this feature's frontend work at his own request (D7); tell Amogh | Pass | Pass |

No violation needs a complexity justification. The agreement that blocked building was recorded on
2026-12-03.

## Project Structure

### Documentation (this feature)

```text
specs/002-lm-agent-pipeline/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── http-api.md
│   └── agents-tools-skills.md
├── checklists/requirements.md
└── tasks.md              # /speckit-tasks, not created here
```

### Source Code (repository root)

```text
backend/app/
├── agents/
│   ├── case_graph.py            new: the stage graph, interrupt, routing
│   ├── lm.py                    change: agentic research, options, new Writer and Critic
│   ├── lm_research.py           new: research items, default plan, merge for loss mitigation
│   ├── communications.py        new: the drafter's one call
│   ├── skills.py                new: select and load skills
│   ├── graph.py, state.py       change: planner and workers supplied by the pillar
│   ├── checkpoint.py            change: commit option
│   ├── jobs.py                  change: pipeline, resume and draft jobs
│   └── tools/
│       ├── lm.py                new: get_waterfall_option, get_hardship_profile, get_case_facts
│       ├── what_if_rules.py     new: rules_what_if
│       └── claims.py            new: check_option_claims
├── services/
│   ├── case_stages.py           new: fingerprints and stage status
│   ├── case_pipeline.py         new: stage runners, refresh_code_stages
│   ├── case_log.py              new: read-only event log
│   ├── lm_pipeline_config.py    new: pipeline settings loader
│   ├── case_events.py           new: intake and recorded dates
│   ├── timing.py, timing_runs.py  new: pure date rules; storage and holds
│   ├── drafts.py, draft_templates.py, draft_checks.py  new
│   ├── second_review.py         new
│   └── rules_config.py, recommendation_runs.py, review_conditions.py,
│       hardship.py, budget_runs.py, completeness_runs.py, review.py, reports.py   change
├── api/routers/                 new: lm_pipeline, drafts, intake, compliance_clock
│                                change: lm_recommendation, hardship
├── db/                          models, enums, migrations 0035 to 0039, seed (lm_reviewer)
└── prompts/                     lm-supervisor@1, lm-guide-researcher@1, regulation-researcher@1,
                                 lm-whatif-analyst@1, lm-writer@2, lm-critic@1, comms-drafter@1,
                                 skills/
backend/config/                  lm_pipeline.yaml, timing_rules.yaml, communications.yaml,
                                 skills.yaml, templates/lm/, agents.yaml, llm.yaml
backend/tests/                   agents/, services/, db/, golden/
data/synthetic/scenarios/angela_whitfield.json     one added pay stub
contracts/openapi.yaml           one PR per phase
frontend/src/
├── app/[pillar]/                new: pipeline, communications; change: recommendation, hardship-budget
├── components/                  pipeline/, communications/, compliance/, review/;
│                                change: recommendation/, copilot/
├── lib/                         api and types for the new paths (npm run gen:types)
└── mocks/                       mocks for the new paths
```

**Structure Decision**: the existing web application layout. Agent work stays in `app/agents`,
rules and arithmetic in `app/services`.

## Delivery phases

Each phase ends with something that can be demonstrated, has its tests written first, and takes
its migration and contract PRs first. `docs/build-log.md` is updated whenever a seed or stand-in is
used.

| Phase | Story | Contents | Migration | Demo at the end |
|---|---|---|---|---|
| 0. Ground | | Team agreement on departures; Angela's pay stub (R18); `lm_reviewer` seed (R19) | none | One missing item on Angela's checklist |
| 1. Pipeline and pause | US1 (P1) | Checkpoint commit; interrupt test; fingerprints and stage status; case graph; rule set by investor; code-stage refresh; pipeline API; pipeline screen | 0035 | Start once, confirm, get rules, lender view and today's report |
| 2. Researched report | US2 (P2) | Skills; new tools; LM planner and workers; prompts; options in the report; option-claim guardrail; known refs; run log with skills; annotations; report screen | in 0035 | Agent run log with tool calls and a checked report |
| 3. Communications | US3 (P3) | Templates; drafter; checks; edit, review, release; communications screen | 0036 | Missing-document request with a caught promise, released and copied |
| 4. Intake | US4 (P4) | Case events; intake API and screen | 0037 | A recorded request with sources and a correction |
| 5. Compliance clock | US5 (P5) | Timing settings and pure date code; items, alerts, holds and overrides; clock panel | 0038 | A cited due date and a held release |
| 6. Second review | US6 (P6) | Sign-off columns; triggers; return; release and edit gates; review panel | 0039 | Two reviewers, with a return |
| 7. Close | | Quickstart end to end on a real provider; tune budgets; update `docs/underwriting-agent-architecture.md` or add a loss mitigation page; correct `docs/loss-mitigation-overview.md`; full checks | | Whole pipeline |

Dependencies: phase 1 before everything. Phases 3 and 4 can run in either order after 2. Phase 5
needs 4. Phase 6 needs 2, and its release gate needs 3. Release gates are one function that later
phases add to.

## Risks

| Risk | Handling |
|---|---|
| Our checkpoint saver has never carried an interrupt | First task of the case graph: a test that pauses, starts a new process and resumes |
| Committing mid-run leaves a pass half written | Each stage is complete in itself and idempotent; the pass shows as failed and resumes |
| Haiku 4.5 uses tools poorly or runs out of steps | Default plan, step budgets, code checks; measured in phase 2 |
| Rule set selection breaks cases without a loan record | Tests seed the record; the refusal message says what is missing |
| The option-claim phrase check misses a paraphrase | Status is always shown from code; the Critic also reads the reasons |
| The scope is large for one spec | Phases demo on their own, so work can stop after any of them |

## Complexity Tracking

No constitution violations to justify.
