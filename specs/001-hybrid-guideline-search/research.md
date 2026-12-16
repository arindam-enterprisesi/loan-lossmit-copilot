# Research: Hybrid Guideline Search

**Date**: 2026-12-02 | **Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

## R1. Embedding model

- **Decision**: `amazon.titan-embed-text-v2:0` on Amazon Bedrock, 1024 dimensions, through the
  existing `Embedder` in `backend/app/llm/embeddings.py`.
- **Rationale**: access confirmed on 2026-12-02; 1024 matches `rag_chunks.embedding` in the schema
  document and settles build-log decision D1.
- **Alternatives**: Cohere Embed (access denied for the project user); OpenAI
  `text-embedding-3-small` (1536 dimensions, no key in use); a Gemini embedding model, which Feature
  Design 5.5 names with "or equivalent".

## R2. Can a similarity cut-off meet the strict rule? (measured)

Measured on 2026-12-02 against all 31 passages, embedding
`<source title> | <section> <heading>\n<text>`, cosine similarity.

| Question group | Result |
|---|---|
| 14 existing answerable | Expected passage ranked 1st for 13; 4th for "What does 1024.41(b) require?" (direct section lookup covers it) |
| 5 reworded examples in the spec | Expected passage ranked 1st for 4, 2nd for 1. Similarity 0.179, 0.217, 0.271, 0.279, 0.304 |
| 2 existing uncovered | Highest similarity 0.267 (jumbo loans), 0.135 (Ohio usury) |
| 5 extra uncovered probes | Highest similarity 0.070 to 0.163 |
| Time | 9.5 s to embed 31 passages; query embedding median 121 ms, maximum 147 ms |

| Cut-off | Reworded examples found | Uncovered questions that match |
|---|---|---|
| 0.250 | 3 of 5 | 1 of 7 (jumbo loans) |
| 0.268 | 3 of 5 | 0 of 7 |
| 0.280 | 1 of 5 | 0 of 7 |
| 0.300 | 1 of 5 | 0 of 7 |

**Findings**

1. Ranking is very good. The difficulty is only where to cut.
2. A cut-off that satisfies the strict rule sits between 0.268 and 0.271 if three of the five
   examples are to be found. That margin is too small to rely on.
3. **The first example chosen for user story 1, scenario 1 could not be met** with this text
   format: the gift funds passage scores 0.179, below the uncovered "jumbo loans" question at 0.267.
   On 2026-12-02 it was replaced with "How old can a paycheck slip be?" (0.304).
4. **SC-002 is at risk.** Uncovered questions close to the sources' subject could score higher than
   0.267 and push the cut-off up.

The five probes are excluded from every evaluation set:

- "How are cryptocurrency holdings counted?"
- "What are the funding fees on a veterans loan?"
- "How do I dispute a property tax bill?"
- "What flood insurance does a coastal home need?"
- "What is the weather in Mumbai today?"

## R3. Improving separation (to try during tuning)

- **Decision**: tune on the reviewed, frozen question sets, comparing in this order: (a) the text
  format above; (b) heading and text without the source title; (c) one vector per sentence, a
  passage scoring its best sentence. Keep the simplest one that meets SC-001 to SC-003 and user
  story 1, scenario 1.
- **Rationale**: ranking is already good, so better separation is the goal. (c) is the most likely
  to lift narrow facts, and may lift uncovered questions too.
- **If none meets SC-002**: stop, report the numbers, and let the team change the spec. The strict
  rule (SC-003) is not loosened to reach it.
- **Alternatives rejected**: a model re-ranker (a model call before "no model call", against
  FR-005); a cut-off relative to the other scores (more parameters than 31 passages can support).
- **Note**: (c) changes the data model to several rows per passage. The model in
  [data-model.md](data-model.md) allows it through `part_no`.

## R4. Combining the two rankings

- **Decision**: reciprocal rank fusion. A passage's fused score is the sum, over the rankings it
  appears in, of `weight / (rrf_k + rank)`. Only passages that passed their own cut-off enter a
  ranking: keyword (existing `min_coverage`) or meaning (`min_similarity`). Passages named by
  section come first, as today. **Every hit keyword search returns is always kept**; passages found
  only by meaning fill the remaining places up to `top_k`. Apart from section hits, the list is
  ordered by fused score.
- **Rationale**: BM25 scores and cosine similarities are on different scales; ranks are not.
- **Alternatives**: weighted sum of normalised scores (needs normalisation choices that are hard to
  justify on this corpus).
- **Starting values**: `rrf_k` 60 (the value in common use), weights 1 and 1.
- **Why keyword hits are kept**: otherwise a keyword hit could fall outside `top_k` once meaning
  hits join, breaking SC-002's "loses no question". Some existing questions already return 5 of
  the 6 places.
- **Cost**: when keyword search fills all `top_k` places, no meaning-only passage is added. None of
  the 14 existing answerable questions does.

## R5. Where similarity is computed

- **Decision**: vectors are stored in Postgres with pgvector; each process loads them once and
  computes similarity in Python.
- **Rationale**: 31 passages. Search needs no database round trip, agents running at once do not
  have to share a session, and unit tests need no database.
- **Alternatives**: an SQL similarity query per search, with an index. Right for thousands of
  passages; the table already supports moving to it.
- **Library**: add `pgvector` for the column type (`numpy` is already installed).

## R6. Preparing passages at startup

- **Decision**: the API (`lifespan`) and the worker (`on_startup`) start preparation as a background
  task. It takes a Postgres advisory transaction lock, reads the stored rows, embeds only passages
  whose hash or model differs, writes them, commits and loads the vectors into memory.
- **Rationale**: startup is never delayed or failed (FR-008); the lock means a passage is embedded
  once when both processes start together.
- **Retry**: a search that finds preparation failed starts another background attempt when
  `retry_after_seconds` has passed. The search itself does not wait.
- **All or nothing**: meaning search is used only when every loaded passage has a current vector.
- **Rows for removed passages** are left in the table and never read: only loaded passages with a
  matching hash are used.

## R7. How search is exposed to callers

- **Decision**: keep `RagStore.search()` as the keyword search, unchanged. Add
  `async RagStore.retrieve()`, which adds meaning search when it has been switched on for that
  process, and move every caller to it.
- **Rationale**: a store built in tests stays keyword-only and calls no provider; FR-009 holds by
  construction.
- **Callers**: `app/rag/answer.py`, `app/agents/tools/guidelines.py`, `app/rag/ask.py`,
  `app/rag/evaluate.py`.

## R8. Gateway and logging

- **Decision**: add `Gateway.embed(task, texts, kind)`; `app/rag` never builds an `Embedder`. Log
  task, provider, model, count, dimension, time and success, never text. Log only the error class on
  failure.
- **Rationale**: constitution principle VII and Feature Design 5.5.

## R9. Recording how passages were found

- **Decision**: no new table and no contract change. The assistant's `guideline.asked` audit event
  gains a `search` entry; the Researcher's `agent_runs.output` gains `searches`; each
  `search_passages` tool call writes mode, scores and how each passage was found into
  `agent_tool_calls.result_summary`.
- **Rationale**: FR-010 and SC-006 with the stores that already exist.

## R10. Settings starting values

| Setting | Start | Basis |
|---|---|---|
| `min_similarity` | 0.30 | Above the highest uncovered score measured (0.267). Replaced by tuning. |
| `rrf_k` | 60 | Common value |
| `keyword_weight`, `meaning_weight` | 1, 1 | No reason yet to favour either |
| `query_timeout_seconds` | 2 | Measured maximum 0.147 s |
| `prepare_timeout_seconds` | 60 | Measured 9.5 s for 31 passages |
| `retry_after_seconds` | 60 | Illustrative |

All are `illustrative`. `retrieval` stays `lexical` until the evaluation passes.
(Changed 2026-12-03: `hybrid` with `min_similarity` 0.27 was committed as an untuned demo setting;
see the note under T044 in `tasks.md`.)

**Measured on 2026-12-03:** the first question embedding in a new process took 5.9 s (later ones
about 0.15 s), so after a restart with the passages already stored the first question fell back to
keywords (`timeout`). Preparation now sends one passage as a throwaway query when it has nothing to
embed (task T049). The limit stays 2 s.
