# Agent, tool, skill and settings contracts

Internal interfaces. Agents, prompts and tool limits are listed in [research.md](../research.md)
R8 to R12.

## Tools (all read-only)

Every tool uses `app.agents.tools.base.Tool` and returns `ToolOutput(text, data, summary,
evidence_refs, numbers)`. Case, session and sources come from `ToolContext`, never from the model.

| Tool | Arguments | Returns | Evidence | Audit keeps |
|---|---|---|---|---|
| `search_passages` | `query, source_set, top_k` | passages from the sources the agent may search | passage IDs | arguments |
| `get_passage` | `passage_id` | one passage, if from an allowed source | passage ID | arguments |
| `get_waterfall_option` | `option` | status, conditions, values, passage IDs from the stored run | condition and passage IDs | arguments |
| `get_hardship_profile` | none | reason, onset, duration, intent as categories, confirmation state, line IDs; no letter text | line and profile IDs | arguments |
| `get_case_facts` | none | `rag.case_facts.facts_for_case` plus recorded case events | document and event IDs | arguments |
| `rules_what_if` | `duration?, intent?, monthly_surplus?, gross_monthly_income?` (at least one; amounts as decimal strings) | hypothetical option statuses and figures with working; stores nothing | `what_if.<n>.<name>` | arguments |
| `check_option_claims` | `text` | sentences that claim conditions met for an option the rules did not mark met | option names | length of text only |
| `lookup_evidence`, `check_wording` | existing | existing | existing | existing |

A tool never raises to the model: `execute` returns an error result it can read.

## Skills

File `app/prompts/skills/<name>@<version>.md`:

```
---
description: one line
---
procedure text
```

`config/skills.yaml` (versioned, labelled):

```yaml
version: "..."
label: illustrative
source: "specs/002-lm-agent-pipeline/research.md R12"
agents:
  guideline_researcher:
    by: option          # repayment_plan, forbearance, ...
    map: {repayment_plan: [lm-investor-repayment-plan@1]}
  regulation_researcher:
    by: completeness    # complete, incomplete
  whatif_analyst:
    by: change          # budget, hardship_duration
  communications_drafter:
    by: draft_type
```

`app.agents.skills.select(agent, key) -> list[Skill]` is pure. Skill text is trusted repository
text placed in the system section; case text stays in tagged data blocks. A skill holds procedure
only: no digits, no blocked wording, no statement of what a rule or regulation says.

## Settings (all versioned and labelled)

| File | Holds |
|---|---|
| `config/lm_pipeline.yaml` (new) | investor to rule set; second-review triggers and home-keeping options; "met" phrases and negations for option claims; hypothetical label |
| `config/timing_rules.yaml` (new) | timing rules with passage ID, event, period, day counting, holds, label; lead time; holiday list with its source |
| `config/communications.yaml` (new) | promise phrases, internal-only patterns, borrower-facing rules |
| `config/templates/lm/<type>.yaml` (new) | sections, fixed text, free-section instructions and length limits |
| `config/skills.yaml` (new) | agent to skills |
| `config/agents.yaml` | `graph.agentic_lm`; step budgets for the new agents |
| `config/llm.yaml` | tasks `regulation_researcher`, `communications_drafter` (the Supervisor, researcher, what-if, Writer and Critic tasks exist) |

## Case graph

```
START -> intake -> documents -> hardship_reading -> budget -> confirmation
confirmation --interrupt while any of the four items is unconfirmed--
confirmation -> (earliest out-of-date stage) | rules -> report_graph -> END
any stage -> END when blocked
```

State holds only IDs, stage outcomes and reasons. `thread_id` is the `lm_pipeline` run.
Routing is code; the graph never calls a model, and `hardship_reading` and `report_graph` call
models only through `app.llm.gateway`.
