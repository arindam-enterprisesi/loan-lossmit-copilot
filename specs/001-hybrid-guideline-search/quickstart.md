# Quickstart: validating Hybrid Guideline Search

How to show the feature works, once built. Interfaces:
[contracts/search-interface.md](contracts/search-interface.md).

## Prerequisites

- Postgres and Redis running (`docker compose up -d postgres redis`).
- AWS region and keys in `.env`, with access to `amazon.titan-embed-text-v2:0`.
- The LLM config the app reads (`LLM_CONFIG_PATH` in `.env`, else `config/llm.yaml`) has
  `embeddings`: provider `bedrock`, model `amazon.titan-embed-text-v2:0`, dimensions 1024.
- Scenarios 3, 5, 6, 7 and 9 need `retrieval: hybrid` in `config/rag.yaml` (set by task T044) and
  the app's database at migration 0034. Scenarios 1, 2 and 8 choose hybrid themselves, and 4 works
  either way. Scenario 2 counts only after the review of the reworded questions (task T038).
- If tuning (task T043) finds no passing setting, set `retrieval: hybrid` locally to check how
  scenarios 3, 5, 6, 7 and 9 behave, then restore the file without committing it. Report scenario 2
  as not passed, with its figures.

## Setup (from `backend/`)

```powershell
uv sync
uv run alembic upgrade head
```

## Checks

```powershell
uv run ruff check . ; uv run ruff format --check .
uv run mypy app
uv run pytest
uv run pytest -m live
```

## Scenarios

| # | Do | Expect | Covers |
|---|---|---|---|
| 1 | `uv run python -m app.rag.evaluate --mode all` | Keyword and hybrid: 14/14 and 2/2 on the existing set | SC-001 |
| 2 | Same report, reworded set | Hybrid finds at least half of the keyword misses, loses none, and every uncovered question returns nothing | SC-002, SC-003 |
| 3 | `uv run python -m app.rag.ask --search-only "How old can a paycheck slip be?"` | A pay stub passage, found by meaning | User story 1 |
| 4 | `uv run python -m app.rag.ask "What are the requirements for jumbo loans?"` | "no supporting passage found", no answer-writing call in the log | FR-005 |
| 5 | In the LLM config the app reads, set only `embeddings.model` to an ID that does not exist (note the real one), restart the API, ask a question | An answer from keyword results, no error; the audit record says `keyword_only` and why. The answer model is untouched | SC-004, SC-006 |
| 6 | Put the real model ID back, do not restart, wait `retry_after_seconds`, ask twice | The second record says `hybrid` | FR-008 |
| 7 | Restart the API and worker together twice | The second start prepares no passage (the log shows one `embed_warm_up` call and no `embed_passages`) and the table has no duplicates; the first question after it is `hybrid` | User story 4 |
| 8 | `uv run python -m app.rag.evaluate --answers --mode hybrid` | Citation validity reported; every shown sentence cites a retrieved passage | SC-005 |
| 9 | Run an underwriting report, open the agent run log | `search_passages` rows show mode and how each passage was found | User story 3 |

Scenarios 5 and 6 can also be run with a fake embedder in tests.
