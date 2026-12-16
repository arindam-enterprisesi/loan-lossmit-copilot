# Research: End-to-End Agentic Loss Mitigation Pipeline

Date: 2026-12-03. Spec: [spec.md](spec.md). Each entry is a decision made for the plan, with the
reason and what was rejected. Code references are to the repository as it stands on
`feat/abhay/speckit-setup`.

## R1. Two graphs: a case graph over the stages, the existing report graph inside it

**Decision**: add `app/agents/case_graph.py`, a LangGraph graph whose nodes are the case stages
(intake, documents, hardship reading, budget, confirmation pause, rules, research and report).
Routing is plain code. It calls the existing report graph (`app/agents/graph.py`) for research and
report. Communications, the compliance clock and review are not graph nodes: the first and last
are started by a person, and the clock is computed whenever events change.

**Rationale**: reuses the Supervisor, sub-agents, Writer, Critic, guardrails and checkpoints as
they are. A node that only a person can trigger adds nothing to a graph.

**Alternatives**: one large graph for stages and agents (mixes two kinds of resume and makes
re-running one agent harder); a hand-written state machine (loses the Postgres checkpoints and
interrupt the user asked for).

## R2. The pipeline run is an `analysis_runs` row, so the checkpoint tables need no change

**Decision**: a pipeline pass is an `analysis_runs` row with a new feature value `lm_pipeline`.
Its ID is the case graph's thread. `agent_checkpoints` and `agent_checkpoint_writes` are reused.

**Rationale**: those tables already require a run, take case and tenant from it by trigger and sit
behind row-level security (migration 0033).

**Alternatives**: case-keyed checkpoint tables (a second saver and second security policy).

## R3. Checkpoints survive a failed job by committing with them

**Decision**: `PgCheckpointSaver` gains a `commit` option, on for loss mitigation. After a
checkpoint (or its pending writes) is stored, the saver commits the session under the shared lock,
so a node's rows and the checkpoint that says it finished are committed together. Underwriting
keeps today's behaviour.

In the case graph, stage services commit their own work (several already do), so a crash can land
between a stage's commit and its checkpoint. Every stage node therefore first asks "is there a
current record for these inputs?" (R4) and skips if so. Running a node twice is safe.

**Rationale**: today `agents/jobs.py` rolls the whole job back, checkpoints included, so resume has
nothing to continue from. Sessions already use `expire_on_commit=False`, and the tenant setting is
re-applied at the start of every transaction (`db/tenant.py`), so committing mid-run is safe.

**Alternatives**: a second session for the saver (a checkpoint could be committed while the rows
it stands for are rolled back); savepoints (do not survive the job's rollback).

## R4. Out of date is computed from input fingerprints, never stored as a flag

**Decision**: each finished stage appends a record holding a hash of its inputs (IDs and versions
only). A stage is out of date when the current hash differs. `services/case_stages.py` is the one
place that computes it.

| Stage | Inputs hashed |
|---|---|
| intake | loan record ID and investor, rule set hash, newest request event |
| documents | documents, their active extraction runs, latest field review, checklist version, reference date |
| hardship reading | letter document and its extraction run, prompt ID |
| budget | hardship profile, confirmations, documents and their extractions, line adjustments, transaction labels, analysis settings |
| confirmation | hardship profile, confirmations |
| rules and lender view | confirmed duration and intent, budget figures, statement fields, loan record, rule set hash |
| research | rules run, effective condition statuses, completeness result, source versions, agent and skill settings |
| report | research record, hardship profile, budget |
| draft | the facts it inserted, template version, settings version |

A fingerprint is taken before the stage reads its inputs, so a change made while it runs leaves
the result out of date. An input the stage writes itself (the budget's transaction labels) is
written before the fingerprint is taken. The report run keeps its fingerprints in the graph state,
and an unfinished run is resumed only if they still match.

A stage from the budget onwards is also out of date while an earlier stage among hardship reading,
budget, confirmation, rules or research that it depends on has a record and is not done for its
current inputs. So a report written again from old research stays out of date, and rules are not
recalculated behind an unfinished confirmation. Condition overrides are not a rules input: they
are applied to the run in place and carried forward, and they change the research inputs.

A recorded wait for confirmation reads as out of date once all four items are confirmed: nobody is
waited on any more, and the pass has to be carried on.

**Rationale**: nothing has to remember to set a flag, so a new kind of change cannot leave a stale
result looking current (SC-008). A change made while a run is in progress shows up the same way.

**Alternatives**: `stale` columns set by each writer (one missed writer is a silent error).

## R5. Code-only stages re-run on input change through one hook

**Decision**: `case_pipeline.refresh_code_stages(case_id)` recalculates completeness, budget, rules,
lender view and timing items. It is called after a document finishes processing, a field is
reviewed, a document type changes, a checklist override, a budget adjustment, a hardship
confirmation and an intake correction, for loss mitigation cases that have a pipeline run. It never
calls a model. A stage whose input is out-of-date AI work (for example the budget after a new bank
statement that is not yet labelled) is left alone and shows as out of date.

Rules are re-run only when their fingerprint changed, because a new waterfall run has no report
yet. `GET .../lm-recommendation/latest` then returns the newest earlier report marked out of date.

**Rationale**: FR-006 and the first clarification.

## R6. The confirmation pause is a LangGraph interrupt

**Decision**: the pause node calls `interrupt()` while any of the four items is unconfirmed. The
resume value is only a signal: the node re-reads the confirmations from the database. When
`confirm_items` leaves all four confirmed and a run is paused, a resume job is queued. On resume the
graph re-checks the earlier stages' fingerprints and goes back to the first one that is out of date.

Other stops (no loan record, no rule set for the investor, documents still processing, no hardship
letter, no case profile) end the pass as `blocked` with the reason. The next start begins at the
top and skips current stages.

At a pause the job ends and the pass stays open. A start while it is paused resumes the same pass.
Code-only stages and the refresh hook (R5) take the existing case lock one stage at a time; no lock
is held across a model call.

**Alternatives**: ending the graph at the pause and recomputing on the next start (works, but the
user asked for pauses to resume from checkpoints).

## R7. Rule set selected by the loan record's investor

**Decision**: `config/lm_pipeline.yaml` maps an investor name to a rule set file. No mapping or no
loan record stops the pipeline and the rules endpoint with a clear message. `DEFAULT_RULE_SET` stays
only for the demo seed and tests.

A recorded request is not required to run the pipeline (the spec lets stages be shown on existing
cases). Without one, the compliance clock says no received date is recorded.

## R8. Seven agents on the shared core

**Decision**:

| Agent | Run-log name | Prompt | Tools |
|---|---|---|---|
| Supervisor | `supervisor` | `lm-supervisor@1` | none |
| Investor guide researcher | `guideline_researcher` | `lm-guide-researcher@1` | `search_passages` (investor guide only), `get_passage`, `get_waterfall_option` |
| Regulation X researcher | `regulation_researcher` (new) | `regulation-researcher@1` | `search_passages` (Regulation X only), `get_passage`, `get_case_facts` |
| What-if analyst | `whatif_analyst` | `lm-whatif-analyst@1` | `rules_what_if`, `get_waterfall_option` |
| Writer | `writer` | `lm-writer@2` | none |
| Critic | `critic` | `lm-critic@1` | `lookup_evidence`, `check_wording`, `get_hardship_profile`, `check_option_claims` |
| Communications drafter | `communications_drafter` (new) | `comms-drafter@1` | none |

Code builds the research items the Supervisor plans over: one per option the rules reached and one
per Regulation X topic raised by the case's facts. `find_gaps` reports items with no supporting
passage; at most one follow-up round runs. If the plan is unusable, default tasks run (one per
reached option plus the two Regulation X questions in `agents/lm.py`).

`AgenticSetup` in `agents/state.py` gains the pillar's planner and a worker per agent name, so
`graph.py` stops assuming underwriting's two sub-agents. Underwriting's behaviour does not change.
A switch `graph.agentic_lm` keeps the classic path available.

**Alternatives**: reuse the underwriting prompts (they speak of underwriters and findings); one
researcher for both sources (loses the separate tool limits).

## R9. Tools keep our `Tool` class

**Decision**: new tools in `app/agents/tools/` use `Tool`, `ToolContext`, `ToolOutput` and `execute`.
`ToolContext` gains the sources an agent may search; `search_passages` filters to them.

**Rationale**: LangChain's `@tool` cannot be imported outside `app/llm`, and the guardrails depend on
each tool returning evidence references and computed figures.

## R10. What-if is computed by the real rules engine

**Decision**: `rules_what_if` builds the case's `RuleInputs` (`recommendation_runs.gather_inputs`),
replaces what was asked (duration, intent, monthly surplus, documented gross monthly income), and
calls `rules_engine.evaluate`. It writes nothing. Assumed judgements are treated as confirmed only
inside the scenario. Every figure is returned with its working and the word hypothetical.

Guardrail: a figure that exists only in a scenario is removed from report text unless the sentence
is labelled hypothetical, and is never allowed in a borrower-facing draft.

## R11. Option claims: structure first, wording check second

**Decision**: the report gains an `options` list. Code writes each option and its status; the Writer
writes only the reason text. `check_option_claims` (tool and code guardrail) flags a sentence that
names an option the rules did not mark met together with a configured "met" phrase, allowing
configured negations. The LM draft check also gets `known_refs` and `known_findings`, which it
lacks today.

**Limit**: a phrase check can miss an unusual paraphrase. The status the reader sees always comes
from code, and the Critic reads the reason text as well.

## R12. Runtime skills

**Decision**: markdown files in `app/prompts/skills/<name>@<version>.md`; `config/skills.yaml` maps
an agent and a code-derived key to skills; `app/agents/skills.py` selects and loads them; prompts get
a `{{skills}}` variable in their system section. No load-skill tool. Each agent run records the
skill IDs used (`agent_runs.skills`), and the run log shows them.

| Agent | Key code selects by |
|---|---|
| Investor guide researcher | options in the task that the rules reached |
| Regulation X researcher | completeness overall (complete or incomplete) |
| What-if analyst | kind of change asked (budget or hardship duration) |
| Communications drafter | draft type |

Tests: each demo case selects the expected skills; every skill file passes the blocked-wording
check and has no digits in its body, so no threshold or period can hide in one.

## R13. Which timing rules ship

**Decision**: three date rules, labelled illustrative because the loaded source is a paraphrase.

| Rule | Counts from | Period (from the passage) | Passage | Holds (illustrative) |
|---|---|---|---|---|
| Acknowledge receipt and say whether complete | request received | 5 days, excluding weekends and legal public holidays | `reg-x-1024-41.b` | release of the borrower status update |
| Referral not before delinquency passes the limit | earliest unpaid due date | 120 days | `reg-x-1024-41.f` | nothing |
| Evaluate a complete application and give written notice | complete application received | 30 days | `reg-x-1024-41.c` | nothing |

Paragraph (g) is a prohibition with no date to compute; it stays a
compliance point in the report.

- Paragraphs (b) and (c) apply only at stated distances from a foreclosure sale. A sale date is an
  optional recorded event; without one the item shows "check whether a sale is scheduled".
- The passages give periods, not holds. **Which step an item holds is our workflow choice**,
  recorded as illustrative, and needs the team's agreement.
- Legal public holidays are a list in the timing settings. The dates must be copied from the
  official federal list when the file is written, not from memory. A year the list does not cover
  gives "not computed", never a guessed date.
- Dates are recorded by a person. "Complete application received" is never inferred from the
  checklist.

For the demo: received 2026-10-14 gives 2026-10-21 for the first rule (no holiday falls in that
span); earliest unpaid due date 2026-08-01 gives 2026-11-29 for the second. The case reference date
is 2026-10-16.

## R14. Communications

**Decision**: three templates in `config/templates/lm/`, each a list of sections of kind `fixed`
(word for word), `list` or `facts` (built by code) or `free` (AI, with instructions and a length
limit). One gateway call per draft returns the free sections only. `services/draft_checks.py`
checks blocked and promising phrases, figures and dates against the inserted facts, fixed-section
hashes, internal-only patterns and, in borrower-facing drafts, any option name in a free section
(stricter than FR-041, and simple to test). A failing section is regenerated once, then flagged.
A recorded release replaces Feature 9's `/approve` endpoint (departure D6).

## R15. Second review

**Decision**: `sign_offs` gains a stage (first or second), an outcome (reviewed or returned) and a
fingerprint of the effective waterfall. Whether a second review is needed is computed in code from
`config/lm_pipeline.yaml`. A record counts only for the report version and waterfall it names, so a
later override shows both reviews as belonging to an earlier version. Underwriting sign-offs are
unchanged.

Release of the borrower status update is refused while a needed second review is missing, including
before the first sign-off.

While a second review is outstanding, every action that can change the rule results, the report or
a draft is limited to the first reviewer (decided by Abhay, 2026-12-03), because each changes what
the second reviewer is looking at. The first sign-off records the settings version that asked for
the second review.

## R16. Out-of-date results cannot be signed off or released

**Decision**: sign-off of an out-of-date report and release of an out-of-date draft are refused
(`409 out_of_date`). Sign-offs and releases already recorded are shown as made on earlier inputs.
After an override, the specialist runs research and report again before signing off; re-running
the Writer alone is not enough.

**Rationale**: FR-006 marks affected releases and reviews out of date; recording a review of text
that no longer matches the waterfall would be misleading.

**Cost**: one extra AI run after an override. **This is a choice to confirm with the user.**

## R17. Event log reuses what is already recorded

**Decision**: the case event log is a read-only merge of `audit_events` (people and stages),
`agent_runs` (AI calls), `agent_tool_calls` and `analysis_runs` (calculations). Stages add `lm.stage_*` audit actions. Calculations
are listed through their runs. No new log table.

**Alternatives**: a new event table (two logs that can disagree).

## R18. Angela's checklist shows two gaps; Feature Design 9.8 expects one

**Finding** (run on 2026-12-03 with `completeness.evaluate` over the scenario file):

```
Pay stubs covering 30 days: 15 of 30 days of pay stubs found
Bank statements covering two months: 1 of 2 months of bank statements found for the account ending 3358
```

**Decision**: add a second September pay stub (period 2026-09-01 to 2026-09-15, gross 2,100.00, net
1,675.00, matching the 15 September payroll deposit) to `angela_whitfield.json`. The two September
stubs then cover 30 days and only the August statement is outstanding. Her documents go from eight
to nine; the tests that count them change. A test first proves the single gap, and the budget and
rules golden figures must not move.

**Alternatives**: loosen the checklist (changes a rule the Feature Design states); accept two items
(contradicts the worked example).

## R19. Second demo specialist

**Decision**: add `lm_reviewer` ("Demo Loss Mitigation Reviewer", role `loss_mitigation`) to the seed,
with the same demo password handling, and a build-log entry.

## R20. Dependencies and versions

No new library. LangGraph (`>=1.2`, already used) provides `interrupt` and `Command`. Task 1 of the
case graph is a test that an interrupt survives a new process through `PgCheckpointSaver`, because
our saver has only been exercised without interrupts. Bedrock runs Claude Haiku 4.5; whether it
meets SC-010 and uses tools well enough is measured in [quickstart.md](quickstart.md), and the step
budgets in `config/agents.yaml` are tuned from that run.

## R21. SAP-built loan records: deferred to separate SAP mapping work

**Decision** (Abhay, 2026-12-03): build this feature on the plan as written and handle SAP mapping
properly in its own day of work later. No SAP table, common-layer table, loader or mapper changes
here.

**Known limits until then**:
- A record built from the SAP replica has investor "Not held in the SAP replica"
  (`config/sap_loan_record.yaml`). No rule set matches it, so under R7 both the pipeline and the
  existing rules endpoint stop for such a case, although the endpoint runs for it today. Demo cases
  with a simulated record are not affected.
- Rebuilding a SAP record updates the same `loan_records` row and raises `record_version`. R4's
  fingerprints and R5's refresh hook do not yet cover this.
