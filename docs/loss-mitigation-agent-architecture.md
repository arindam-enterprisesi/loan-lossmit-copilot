# Loss mitigation agents: architecture

How the loss mitigation pipeline takes a case from its documents to a reviewed report and drafts
(Feature Design 7 to 9; specification in `specs/002-lm-agent-pipeline/`). Source:
`backend/app/agents/loss_mitigation/pipeline.py` (the case graph), `graph.py`, `run.py`, `supervisor.py`
and `case.py` (the report graph and its Supervisor), the sub-agent files beside them, `tools/`,
`common/skills.py`, `middleware.py` (what runs around every model and tool call), `communications.py`
(the drafter), and the settings in `backend/config`. A map of the folder is `backend/app/agents/README.md`. The agents read, classify and write narrative. Code does the arithmetic
and applies the rules, and people record every judgement and review. Nothing is sent.

## 1. The case graph: one pass over a case

```mermaid
flowchart TD
    UI["Pipeline screen: Start"] -->|"POST lm-pipeline, poll job"| API["API (FastAPI)"]
    API -->|"queue run_lm_pipeline"| W["Worker (arq)"]
    W --> IN

    subgraph CG["Case graph (LangGraph, checkpointed in Postgres)"]
        direction TB
        IN["intake (code)<br/>loan record, investor's rule set"] --> DOC["documents (code)<br/>completeness checklist"]
        DOC --> HR["hardship_reading (model)<br/>letter to profile, quotes verified"]
        HR --> BUD["budget (code; model labels transactions)"]
        BUD --> CONF{"confirmation<br/>all four items confirmed?"}
        CONF -->|"no: interrupt"| PAUSE["pass waits for a person"]
        PAUSE -->|"confirmations resume it"| CONF
        CONF -->|"an earlier stage is out of date"| IN
        CONF -->|"yes"| RULES["rules (code)<br/>waterfall and lender view"]
        RULES --> REP["report_graph<br/>research and report"]
    end

    REP --> DB[("Postgres: stage records,<br/>results, report, agent runs")]
    DB --> API --> UI
```

- Any stage can end the pass as `blocked` (something a person must provide: no loan record, no rule
  set for the investor, no readable document, no hardship letter) or `failed`. Confirmation is the
  only pause.
- Each stage writes a record with a fingerprint of its inputs (IDs and versions). A stage that is
  current is skipped, so a restart or a second start repeats nothing.
- Out of date is computed, never stored. After a correction the code-only stages (completeness,
  budget, rules, lender view, compliance clock) recalculate at once with no model call; research and
  report show as out of date until a person starts the pipeline again.
- The graph holds IDs, outcomes and reasons only, and never calls a model itself.

## 2. The report graph: agents, tools and skills

```mermaid
flowchart TD
    SUP["research: Supervisor agent<br/>over the items code listed;<br/>its tools are the three sub-agents<br/>and coverage (code)"] --> GR["Investor guide researcher"]
    SUP --> RR["Regulation X researcher"]
    SUP --> WI["What-if analyst"]
    GR --> MERGE["merge (code): checked results only"]
    RR --> MERGE
    WI --> MERGE
    MERGE --> WRITE["Writer: option reasons and narrative"]
    WRITE --> CRITIC["Critic"]
    CRITIC -->|"fix, once"| WRITE
    CRITIC --> GUARD["guardrails (code)"]
    GUARD --> FIN["finalize (code): report sections"]
```

The items are one per option the rules reached and one per Regulation X topic that applies to the
case (`regulation_topics` in `config/lm_pipeline.yaml`). The Supervisor calls the sub-agents as tools; each
tool refuses a task for an unknown item, a repeat, or one over `graph.max_lm_research_tasks`, and checks the
sub-agent's answer before it is kept. If no sub-agent produced a checked result, code runs a default plan. The
whole research is one graph node, so one checkpoint: a failure part way reruns it.

| Agent | Prompt | Tools | May search | Skill chosen by code from |
|---|---|---|---|---|
| Supervisor | `lm-supervisor@2` | `ask_guide_researcher`, `ask_regulation_researcher`, `ask_whatif_analyst`, `coverage` | nothing | |
| Investor guide researcher | `lm-guide-researcher@4` | `search_passages`, `get_passage`, `get_waterfall_option` | investor guide only | the options in its task |
| Regulation X researcher | `regulation-researcher@2` | `search_passages`, `get_passage`, `get_case_facts` | Regulation X only | the checklist outcome |
| What-if analyst | `lm-whatif-analyst@5` | `rules_what_if`, `get_waterfall_option` | nothing | the kind of change asked |
| Writer | `lm-writer@5` | none | nothing | |
| Critic | `lm-critic@2` | `lookup_evidence`, `check_wording`, `get_hardship_profile`, `check_option_claims` | nothing | |
| Communications drafter | `comms-drafter@1` | none | nothing | the draft type |

- Tools are read-only. `rules_what_if` runs the investor's own rules with something changed, stores
  nothing and labels every figure hypothetical.
- A what-if analyst that stops without running `rules_what_if` is reminded once. A scenario is kept
  only if it cites a result that tool returned, unless the tool failed and the scenario says what
  could not be tried. Rejected references are recorded with the removal. Scenarios are numbered
  across the whole run, so a reference names one result, and their text is written without refs
  or status codes.
- A Supervisor question with decision wording, or suggesting that a recorded value be changed, is
  replaced by the standard question for its item.
- Skills (`app/prompts/skills/`, mapped in `config/skills.yaml`) are procedure text only: no figure,
  period or statement of a rule. Their names and versions are recorded on each agent run.
- No agent is given the hardship letter's words. The Writer, Critic and sub-agents see categories,
  confirmation state and line IDs.
- One failed agent leaves only its part "not available". It can be run again alone.

### What the guardrails remove

Code, after the Critic: a figure that is not a stored result; a what-if figure in a sentence that
does not say "hypothetical"; a reference or passage citation that was not retrieved in this run;
decision wording; a sentence suggesting that a recorded value or status be changed
(`change_suggestions` in `config/lm_pipeline.yaml`); on a case where no person has replaced a
rule result, a checklist result or a hardship value, any sentence speaking of an override; a
sentence calling expenses documented (they are stated or observed); a sentence saying an option's conditions are
met when the rules did not mark it met; and a sentence saying the rules did not reach an option
they checked.

Just before a report is saved, code reads every text field of it once more, including the record
of the research and of these checks, and takes out any sentence with decision wording or breaking
one of those three wording rules (`app/agents/loss_mitigation/final_wording.py`). "Facts to check" then loses its
repeats and each line starts with a capital. The raw agent outputs, kept as the audit record, are
sent by the API without decision wording. Removals are listed on the report without the removed
words. Code writes each option's name and status, in the investor's order and never ranked.

## 3. Case communications

Three drafts from versioned templates (`config/templates/lm/`): internal case summary,
missing-document request and borrower status update. Code writes the fixed text, lists and figures;
the drafter writes only the free sections, in one call with no tools. Code checks them (decision
words, promises, unmatched figures and dates, and for borrower-facing drafts internal fields, option
names and what-ifs), writes a failing section once more and then flags it.

A person edits, marks a version reviewed and records its release, which gives text to copy. The
system does not send it. A release covers one version of the text and facts.

## 4. Holds and reviews

```mermaid
flowchart LR
    R["Report current"] --> S1["First sign-off<br/>records a review"]
    S1 -->|"no trigger"| DONE["reviewed"]
    S1 -->|"a condition was overridden, or no<br/>home-keeping option has its conditions met"| W2["awaiting a second, different person"]
    W2 -->|"records a review"| DONE
    W2 -->|"returns with a reason"| S1
```

| Stops | What | Ends when |
|---|---|---|
| `409 out_of_date` | sign-off, draft release | research and report are run again, or the draft is written again |
| `409 on_hold` | sign-off, or release of a named draft, held by a compliance clock item | the item is marked dealt with, or the hold is overridden with a reason |
| `409 second_review_in_progress` | changes to results, report or drafts, for anyone but the first reviewer | the second person records a review or returns |
| `409 second_review_outstanding` | release of the borrower status update | the second review is recorded, where one is needed |
| `409 not_reviewed`, `409 failed_checks` | draft release | the version is reviewed; the flagged sections are corrected |

The compliance clock (`config/timing_rules.yaml`) computes cited dates in code from dates a person
recorded. Holds are our illustrative workflow choice. It never says whether anyone complied, and it
is not legal advice.

## 5. Trail

The case event log is a read-only merge of audit events, agent runs, tool calls and analysis runs.
Its summaries are built from IDs, statuses and counts. Application logs hold IDs, task names and
token counts, never document or borrower text. Every run records the versions of the settings,
prompts and skills it used.

## Settings

| File | Holds |
|---|---|
| `config/lm_pipeline.yaml` | investor to rule set, checklist, option claim phrases, change suggestion and expense wording patterns, Regulation X topics, second review triggers |
| `config/agents.yaml` | `graph.agentic_lm` (off: fixed questions, no Supervisor or sub-agents), step, task and context budgets |
| `config/llm.yaml` | provider and model per task |
| `config/skills.yaml` | agent to skills |
| `config/communications.yaml`, `config/templates/lm/` | promise and internal-only patterns, draft templates |
| `config/timing_rules.yaml` | timing rules, lead time, holidays and their source |

All are versioned and labelled. Those named here are `illustrative`.
