# Internal Interfaces: Hybrid Guideline Search

`contracts/openapi.yaml` does not change. These are the interfaces between backend packages.

Terms: word search is `keyword` (evaluation mode) and `words` (`found_by`); search by meaning is
`meaning`; combined search is `hybrid`; a search that ran on words only is recorded `keyword_only`.

## Gateway (`app/llm/gateway.py`)

```python
async def embed(
    self, task: str, texts: Sequence[str], *, kind: Literal["documents", "query"]
) -> EmbeddingResult
```

- Provider, model and dimension come from `embeddings` in the LLM config. The gateway builds a new
  embedder when those settings change; no restart is needed.
- `kind="query"` takes exactly one text.
- Any provider or dimension failure raises `GatewayError`.
- Logs: task (`embed_passages` or `embed_query`), provider, model, count, dimension, latency,
  success. Never text.

## Search (`app/rag/store.py`)

```python
def search(question, source_set="all", k=None) -> list[Hit]                  # unchanged: keywords
async def retrieve(question, source_set="all", k=None) -> Retrieval          # what callers use
```

`Retrieval` holds `hits` and `record` (see [data-model.md](../data-model.md)).

| Rule | Requirement |
|---|---|
| With no meaning index, or one that cannot be used, `hits` equals `search()` | FR-009, SC-004 |
| Passages named by section come first, within the source set | FR-003 |
| A passage appears once and only from the chosen source set | FR-006 |
| A passage enters a ranking only if it passes that ranking's cut-off | FR-004 |
| Every hit `search()` returns is kept; passages found only by meaning fill the remaining places up to `k`; apart from section hits, order is by fused score | FR-001, SC-002 |
| A question with no search words and no named section returns nothing and is not embedded | Spec edge case |
| Only the question text is embedded; case facts never are | FR-012 |
| A query slower than `query_timeout_seconds` gives keyword results | User story 4 |
| `retrieve` never raises because of meaning search | FR-009 |

Only `app/rag` may call `search()` directly; a test enforces this.

## Preparation (`app/rag/meaning.py`)

```python
def enable_meaning_search(store=None, gateway=None, repository=None) -> None
    # attach an index and start preparing; never raises
async def prepare(store, gateway=None, repository=None) -> state
    # for command-line tools and tests: wait for the result
```

Called by `app/main.py` (`lifespan`) and `app/worker.py` (`startup`) with no arguments: the loaded
store is used. It does nothing when `retrieval` is `lexical`, and then does not load the sources
either, so a startup with meaning search off is as before.

## Settings (`backend/config/rag.yaml`)

| Key | Type | Meaning |
|---|---|---|
| `retrieval` | `lexical` or `hybrid` | `lexical` switches meaning search off |
| `min_similarity` | decimal string, 0 to 1 | Meaning cut-off |
| `rrf_k` | integer >= 1 | Fusion constant |
| `keyword_weight`, `meaning_weight` | decimal string >= 0 | Fusion weights |
| `query_timeout_seconds` | decimal string > 0 | Longest wait for a question's embedding |
| `prepare_timeout_seconds` | integer > 0 | Longest preparation attempt |
| `retry_after_seconds` | integer > 0 | Shortest gap between attempts |
| `passage_text` | `titled`, `untitled` or `sentences` | How a passage is turned into text to embed (research R3) |

Existing keys are unchanged. `version` is bumped and `label` stays `illustrative`.

## Records

- Audit event `guideline.asked`: `after.retrieved` entries gain `found_by`, `similarity`, `fused`;
  `after.search` holds `mode`, `reason`, `model`, `settings_version`.
- `agent_runs.output` of the Researcher gains `searches`: one full search record per question, with
  its passage list.
- `agent_tool_calls.result_summary` of `search_passages`: mode (and reason), then each passage ID
  with how it was found and its scores. No passage or question text.

## Command line

```text
uv run python -m app.rag.evaluate [--answers] [--provider NAME] [--mode keyword|meaning|hybrid|all] [--sweep]
uv run python -m app.rag.ask [--search-only] "question"
```

The evaluation report gives, for each mode and question set: retrieval hit rate, no-support
accuracy, each question's result, and for the reworded set the SC-002 figure (questions found out of
those keyword search misses) and any question that keyword search finds and hybrid loses. It says
when the reworded set has not been reviewed.
