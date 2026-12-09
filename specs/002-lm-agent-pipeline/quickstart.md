# Quickstart: validating the loss mitigation pipeline

How to prove each phase works. Interfaces are in [contracts/](contracts/), data in
[data-model.md](data-model.md).

## Setup

```bash
# from backend/
uv sync
uv run alembic upgrade head
uv run python -m app.db.reset_demo          # synthetic documents, loan record, demo users
```

Run the API, the worker and the frontend as in the repository README. A real run needs
`PIPELINE_LLM=auto` and a working provider (`uv run python -m app.llm.smoke --provider bedrock`).
Sign in as `lm_specialist`; `lm_reviewer` is the second reviewer.

## Checks for every phase

```bash
# from backend/
uv run ruff check . && uv run ruff format --check .
uv run mypy app
uv run pytest                      # golden tests must stay green
# from frontend/
npm run lint && npm run typecheck && npm test
# from the repo root
npx @redocly/cli lint contracts/openapi.yaml
```

## Phase 1: pipeline and pause (story 1)

1. Open Angela Whitfield, start the pipeline once.
2. Expect intake, documents, hardship reading and budget to finish and the case to wait for
   confirmation. No rule result uses duration or intent.
3. Restart the worker, then confirm all four items. The pass resumes without repeating a stage.
4. Expect: loan modification conditions met; repayment plan, forbearance and payment deferral not
   met; short sale and deed-in-lieu not reached; target payment 1,470.00; foreclosure loss
   16,310.00; modification cost 13,893.00; difference 2,417.00.
5. Correct a statement value. Rules and lender view recalculate at once with no AI call; the report
   shows as out of date.
6. Make the report stage fail (test hook), start again: finished stages are not repeated.

## Phase 2: researched report (story 2)

1. Run to a report. Open the run log: Supervisor, both researchers, what-if analyst, Writer,
   Critic, their tool calls and the skills each used.
2. Every figure matches a stored or hypothetical-labelled result; every citation opens a passage.
3. With a stubbed Writer that calls forbearance conditions met, the Critic returns the draft once
   and the sentence is removed and listed as removed.
4. Fail one researcher: that part reads "not available", the report completes, the researcher can
   be re-run alone.
5. Time the run from start to report (SC-010: at most 5 minutes of waiting). Note tool use and
   token counts for Haiku 4.5 and adjust step budgets if an agent runs out.

## Phase 3: communications (story 3)

1. Before any report, generate the missing-document request. It lists exactly one item, the August
   2026 bank statement.
2. Stub the drafter to write that she is likely to receive a modification: the check catches it,
   regenerates once, then flags.
3. Edit a free section, review, release, copy. The banner says the system does not send it.
4. Edit again: the release no longer covers the new version.

## Phase 4: intake (story 4)

Record a request received 2026-10-14. Correct it with a reason; the original stays. A case whose
loan record names an investor with no rule set stops with a message.

## Phase 5: compliance clock (story 5)

1. With the date in use 2026-10-16 (Angela's reference date, shown on screen), the
   acknowledgment item is due 2026-10-21 with its working, passage and label.
2. Record earliest unpaid due date 2026-08-01: the referral item reads 2026-11-29.
3. Releasing the status update is held; analysis and drafting still run. Override with a reason.

## Phase 6: second review (story 6)

1. Angela with no override: one sign-off, no second review.
2. Override a condition, start the pipeline again (research and report run again), sign off as
   `lm_specialist`: waiting for second review.
3. Releasing the status update is refused; the other two drafts can be released.
4. `lm_specialist` cannot record the second review. `lm_reviewer` returns it with a reason;
   `lm_specialist` signs again; `lm_reviewer` records the review.

## End to end

Across all of it: no screen, report or draft uses approve, deny, offer, eligible or qualifies;
nothing is sent; every action appears in the case event log with a person or system step and a time.
