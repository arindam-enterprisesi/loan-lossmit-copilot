# Implementation Plan: Hybrid Guideline Search

**Branch**: `feat/abhay/speckit-setup` | **Date**: 2026-12-02 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-hybrid-guideline-search/spec.md`

## Summary

Add search by meaning beside the existing keyword (BM25) search and combine the two by reciprocal
rank fusion. Passages are embedded with Amazon Titan Text Embeddings V2 through the LLM Gateway,
stored in a new `rag_chunks` table and prepared in the background when the API and worker start.
Whenever meaning search cannot be used, results are exactly today's keyword results. Implements
Feature Design 5.4 to 5.8. Design reasons and measurements are in [research.md](research.md).

> **Known risk.** A measurement on 2026-12-02 shows that SC-002 is at risk under the strict cut-off
> (research R2). SC-003 stays strict. User story 1, scenario 1 now uses "How old can a paycheck
> slip be?", whose passage scored above every uncovered question measured, by a small margin; the
> earlier gift funds example could not pass.

## Technical Context

**Language/Version**: Python 3.12

**Primary Dependencies**: FastAPI, arq, SQLAlchemy 2 (asyncpg), Alembic, Pydantic,
`langchain-aws` (inside `app/llm` only), `pgvector` (new)

**Storage**: Postgres 16 with pgvector (extension already created by migration 0001); new table
`rag_chunks`

**Testing**: pytest with a fake embedder; database tests on the throwaway Postgres database; one
`live` test against Bedrock; the evaluation command

**Target Platform**: Linux containers (docker compose) and Windows host for development

**Project Type**: Web service (backend only; no frontend or API contract change)

**Performance Goals**: A question's embedding within 2 s or keyword results are used (measured:
about 0.12 s). Preparing 31 passages takes about 10 s, in the background.

**Constraints**: Startup never delayed or failed by meaning search; only passages and questions are
sent for embedding; no passage or question text in logs; uncovered questions return nothing

**Scale/Scope**: 5 sources, 31 passages; two processes (API and worker)

## Constitution Check

*GATE: checked before Phase 0 and again after Phase 1 design.*

| Principle | Result | How |
|---|---|---|
| I. Code does all arithmetic | Pass | Similarity and fusion are code. They are search relevance, not money or a borrower ratio, so floats, as `app/rag/store.py` already does; settings are read as `Decimal` |
| II. Every finding links to evidence | Pass | Passage IDs and citation checks unchanged; only retrieved passages may be cited |
| III. People make every decision | Pass | No new user-facing text; existing decision-word checks stay |
| IV. No invented thresholds | Pass | All new values in `rag.yaml`, versioned, `illustrative`, with their basis (research R10) |
| V. Document text is data | Pass | Embedding follows no instructions; prompts unchanged |
| VI. Corrections never overwrite | Not applicable | `rag_chunks` is a rebuildable cache of the source files, not a record of a correction |
| VII. Model access is isolated | Pass | New `Gateway.embed`; the provider SDK stays in `app/llm` |
| VIII. Every change is tested | Pass | Tests listed below; golden tests untouched |
| Workflow: migration in its own PR | **Exception** | Migration 0034 ships in the same PR as the feature. Reason in Complexity Tracking |
| Workflow: folder owners | Pass | `db`, `config`, `api` are Abhay's; `llm`, `rag`, `agents` are shared; `frontend` untouched |
| Technical constraint: departure from the Feature Design | Pass | Keyword search beside embeddings (5.4, 5.5), agreed by Amogh. pgvector instead of a local vector library (5.7), as the build plan already states |

One exception, written down under Complexity Tracking. The post-design check gives the same result.

## Project Structure

### Documentation (this feature)

```text
specs/001-hybrid-guideline-search/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/search-interface.md
├── checklists/requirements.md
└── tasks.md                      # made by /speckit-tasks
```

### Source Code (repository root)

```text
backend/
├── app/
│   ├── llm/gateway.py            # add embed()
│   ├── llm/embeddings.py         # reuse; load .env keys for the Bedrock client
│   ├── rag/config.py             # new settings
│   ├── rag/store.py              # Hit fields, retrieve()
│   ├── rag/hybrid.py             # new: rank fusion (pure)
│   ├── rag/meaning.py            # new: index state, preparation, retry, scoring
│   ├── rag/vectors.py            # new: read and write rag_chunks, advisory lock
│   ├── rag/answer.py             # use retrieve(); search record
│   ├── rag/ask.py                # use retrieve()
│   ├── rag/evaluate.py           # modes, reworded set, SC-002 figure
│   ├── rag/eval_reworded.yaml    # new: drafted, reviewed, then frozen
│   ├── agents/tools/guidelines.py  # use retrieve(); record in the summary
│   ├── agents/workflow.py        # keep search records in the Researcher's output
│   ├── api/routers/guidelines.py # search record in the audit event
│   ├── db/models/guidelines.py   # new: RagChunk
│   ├── db/migrations/versions/0034_rag_chunks.py
│   ├── main.py                   # start preparation
│   └── worker.py                 # start preparation
├── config/rag.yaml               # new settings, version bump
├── config/llm.yaml               # embeddings: Titan v2, 1024; version bump
└── tests/
    ├── rag/                      # fusion, cut-offs, fallback, preparation, evaluation
    ├── llm/                      # gateway embed, live test, isolation
    └── db/                       # migration, concurrent preparation, audit record
docs/
├── build-log.md                  # D1 decided
├── database-schema.md            # rag_chunks as built
└── architecture.md               # guideline retrieval section
```

**Structure Decision**: extend the existing backend packages; no new service or package.

## Delivery order

Each step is its own commit, tests first.

1. **Migration**: `pgvector` dependency, `RagChunk` model, migration 0034, `test_migration`
   table list, schema document. It follows 0033.
2. **Gateway embeddings**: `Gateway.embed`, `llm.yaml` embeddings and version, tests, live test.
3. **Search**: settings, fusion, `retrieve()`, callers moved, search records.
4. **Preparation**: vector storage, advisory lock, background start, retry, API and worker hooks.
   A shared test fixture keeps startup from calling a provider.
5. **Evaluation**: modes and report. Claude drafts the reworded set; Abhay or Amogh reviews it;
   it is then frozen with `reviewed_by` and `frozen_on`.
6. **Tuning**: research R3 in order. Set `min_similarity`, then `retrieval: hybrid`, only if
   SC-001 to SC-003 and user story 1, scenario 1 pass. Otherwise report and stop.
7. **Docs**: architecture and build log.

## Tests

| Area | Cases |
|---|---|
| Fusion | Order, a passage in both rankings once, section hits first, `top_k`, source set |
| Cut-offs | Below both dropped; either one keeps; no search words returns nothing without embedding |
| Fallback | Disabled, not prepared, preparing, service error, time limit, model or dimension mismatch: each equals `search()` and records its reason |
| Preparation | Only changed passages embedded; model change re-embeds all; failure then retry after the interval; two concurrent runs embed each passage once |
| Records | Assistant audit event, Researcher output, tool-call summary; no text in logs |
| Guards | Only `app/rag` calls `search()`; provider isolation; startup in tests calls no provider |
| Existing | 16 questions stay 14/14 and 2/2; golden tests unchanged |

## Local setup note

The running app reads the file named by `LLM_CONFIG_PATH` (now `config/llm.local.yaml`, which is
not in git and still says OpenAI, 1536). It needs the same `embeddings` block as `llm.yaml`, or
meaning search stays off and results are keyword only.

## Complexity Tracking

| Violation | Why needed | Simpler alternative rejected because |
|---|---|---|
| Development workflow: "A change to `contracts/` or a database migration MUST go in its own small PR, merged first." Migration 0034 ships in one PR with the feature | Abhay decided on 2026-12-02 to deliver this work as one single PR. Migration 0034 only adds a new table, nothing existing reads it, and its downgrade drops it | A separate migration PR would first need migration 0033, which is on this branch and not yet in `main` |

This exception covers this feature only. `CLAUDE.md` and the constitution are unchanged.
