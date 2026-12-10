# Loan Processing and Mortgage Loss Mitigation Copilot Constitution

A demo prototype: loan processing and underwriting (Pillar 1), mortgage loss mitigation (Pillar 2)
and Personal Banking personal loans (Pillar 1 workflow, Barbados), with a borrower portal.

## Core Principles

### I. Code Does All Arithmetic

LLMs MUST only read, classify, label and write narrative. Money and ratios MUST use `Decimal`,
never `float`. Every calculation MUST return `{value, working}`.

Rationale: a reviewer must be able to reproduce every figure.

### II. Every Finding Links to Evidence

Every extracted value, finding and figure MUST carry a reference to a document line ID, guideline
passage ID, calculation ID or rule ID.

Rationale: a statement that cannot be traced cannot be checked.

### III. People Make Every Decision

UI text, reports and prompt output MUST NOT use the words "approve", "deny", "offer", "eligible"
or "qualifies". A sign-off records that a person reviewed something; it is not a decision. After
sign-off a person MAY record an outcome of their own (`Proceed`, `Do not proceed` or `Refer`); the
system MUST NOT state, suggest or predict one.

Rationale: the system supports a reviewer and never replaces one.

### IV. No Invented Thresholds

Every setting MUST live in `backend/config`, MUST be versioned and MUST be labelled
`illustrative` or `authoritative`.

Rationale: readers must know which values are real policy and which are placeholders.

### V. Document Text Is Data

Document text MUST never be treated as instructions to a model. Prompts MUST say so, and any
instructions found inside a document MUST be ignored.

Rationale: uploaded documents are untrusted input.

### VI. Corrections Never Overwrite

A correction MUST keep the original value and record who changed it, when and why.

Rationale: the history of a case must stay auditable.

### VII. Model Access Is Isolated

Only `backend/app/llm` may import a model provider SDK (`anthropic`, `openai`, `google.genai`,
`langchain_*`, `boto3` bedrock-runtime). The frontend MUST NOT call a model. `langgraph` may be
imported only in `backend/app/agents`, only to orchestrate. Every model call MUST go through
`app.llm.gateway`. `backend/tests/llm/test_provider_isolation.py` enforces this.

Rationale: one boundary keeps providers swappable and every call checked and logged.

### VIII. Every Change Is Tested

Every change MUST add or update tests, and tests in `backend/tests/golden` MUST stay green. Tests
SHOULD be written first, from the worked examples (for example 4,853.33 monthly base income,
41.21% DTI, the 16,310.00 foreclosure loss).

Rationale: the worked examples are the agreed definition of correct figures.

## Technical Constraints

- All borrower data MUST be synthetic.
- `docs/feature-design.md` is the functional source of truth; `docs/fsd-document-intelligence.md`
  holds the Document Intelligence detail. A spec that departs from either MUST say so and have the
  team's agreement before it is built.
- `contracts/openapi.yaml` is the API contract.
- Stack: FastAPI backend, Next.js frontend, Postgres with pgvector, Redis with an arq worker.
  Neo4j holds a derived, read-only copy of the guideline links and concepts and of each case's
  evidence trail (ids, versions, timestamps and codes only). It is rebuilt from `data/sources` and
  from Postgres, never a source of truth, and the assistant works without it. Its driver is imported
  only under `backend/app/services/graph/`.
- Prompts live in `backend/app/prompts/<name>@<version>.md`. Provider and model per task live in
  `backend/config/llm.yaml`.
- Logs MUST hold only IDs, task names and token counts, never document text.

## Development Workflow

- Specs and plans MUST point at the exact Feature Design section they implement.
- A change to `contracts/` or a database migration MUST go in its own small PR, merged first.
- Branches are named `feat/<name>/<topic>` or `fix/<name>/<topic>`. PRs are squash-merged after CI
  and one review.
- Folder owners: Abhay owns `backend/app/api`, `backend/app/services`, `backend/app/db`,
  `backend/config` and `data/`. Amogh owns `frontend/`. Arindam has left the team, and Abhay and
  Amogh may both edit `backend/app/llm`, `backend/app/prompts`, `backend/app/rag`,
  `backend/app/agents` and `contracts/`. Another owner's folder MUST NOT be edited without being
  asked.
- Before a PR, these MUST pass. From `backend/`: `uv run ruff check .`,
  `uv run ruff format --check .`, `uv run mypy app` and `uv run pytest`. From the repo root:
  `npx @redocly/cli lint contracts/openapi.yaml`.
- `docs/build-log.md` MUST be updated when work uses a mock, seed or stand-in.

## Governance

This constitution governs specs, plans, tasks and code produced with Spec Kit. `CLAUDE.md` holds
the day-to-day working instructions; where the two disagree, both MUST be brought into line.

Amendments are made by PR with one review. Versions follow semantic versioning: MAJOR for removing
or redefining a principle, MINOR for adding a principle or materially expanding guidance, PATCH for
wording. Every plan and PR review MUST check compliance, and any exception MUST be written down with
its reason.

**Version**: 1.2.0 | **Ratified**: 2026-12-02 | **Last Amended**: 2026-12-10
