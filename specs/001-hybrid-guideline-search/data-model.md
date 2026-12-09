# Data Model: Hybrid Guideline Search

## Stored: `rag_chunks` (migration 0034)

The search representation of a passage. The source files stay the source of truth; this table can be
emptied and rebuilt at any time. Reference data: no case, no tenant, no Row-Level Security.

| Column | Type | Rules |
|---|---|---|
| `id` | uuid | Primary key, default `gen_random_uuid()` |
| `passage_id` | text | Not null. `<source id>.<section id>` |
| `part_no` | integer | Not null, default 0, `>= 0`. 0 is the whole passage; other values allow research R3(c) |
| `source_id` | text | Not null |
| `section` | text | Not null |
| `heading` | text | Not null |
| `text` | text | Not null. The text that was embedded for this part |
| `content_hash` | varchar(64) | Not null. SHA-256 of `text` |
| `embedding_model` | text | Not null. `<provider>:<model>` |
| `embedding` | vector(1024) | Not null |
| `created_at` | timestamptz | Not null, default `now()` |
| `updated_at` | timestamptz | Not null, default `now()` |

Unique: (`passage_id`, `part_no`). No vector index (research R5).

**Departure from `docs/database-schema.md`**: no `guideline_sources` or `guideline_questions` table
(sources are files; questions are in the audit log), no `tsv` (keyword search runs in code), no
`page` or `paragraph_ref`. Update that document in the same change as the migration.

**One model per index**: another embedding model of 1024 dimensions re-embeds every row. Another
dimension needs a new migration.

## In memory

### Meaning index (one per process)

| Field | Meaning |
|---|---|
| `state` | `idle`, `preparing`, `ready`, `failed` |
| `vectors` | Parts by passage ID, only when `ready` |
| `model` | `<provider>:<model>` the vectors came from |
| `last_attempt` | When preparation last started |
| `reason` | Why the last attempt failed |

```text
idle ──start──> preparing ──all passages current──> ready
                    │
                    └──error or time limit──> failed ──search after retry interval──> preparing
```

A process where meaning search was never switched on has no meaning index.

### Hit (extends the existing dataclass; new fields have defaults)

| Field | Meaning |
|---|---|
| `passage`, `source`, `coverage`, `direct` | As today |
| `score` | Keyword (BM25) score, as today; 0 when found only by meaning |
| `similarity` | Cosine similarity, or none |
| `fused` | Fused rank score, or none in keyword-only results |
| `found_by` | Any of `section`, `words`, `meaning` |

### Search record

| Field | Meaning |
|---|---|
| `mode` | `hybrid` or `keyword_only` |
| `reason` | None when hybrid; else `disabled`, `not_prepared`, `preparing`, `service_error`, `timeout`, `model_mismatch` |
| `model` | Embedding model, when hybrid |
| `settings_version` | `rag.yaml` version |
| `passages` | For each: `passage_id`, `found_by`, `score`, `similarity`, `fused` |

Scores are search relevance, not money or a ratio about a borrower, so they are floats. Settings are
read as `Decimal` from strings, as `rag.yaml` does today.

### Evaluation question

| Field | Meaning |
|---|---|
| `question`, `source_set` | As asked |
| `expected` | Passage IDs, any of which counts; empty means no support expected |

The reworded set also records, once for the whole file, `reviewed_by` and `frozen_on`.
