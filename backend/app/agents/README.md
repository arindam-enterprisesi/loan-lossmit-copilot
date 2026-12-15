# The agents folder: a map for a learner

Read time: about 10 minutes. Everything here is written against the LangChain and LangGraph docs, so
each file can be matched to a page in them. Rules that still hold are at the end.

The agents **read, search, label and write**. Code does every calculation and every check, and a
person makes every decision. A model proposes; code disposes.

## The five ideas from the docs, and where each lives

| Docs concept | In this repo | Docs page |
|---|---|---|
| Tools | `tools/*.py`: plain `@tool` functions | [Tools](https://docs.langchain.com/oss/python/langchain/tools) |
| Agents | `common/invoke.py` (`make_agent`, `run_agent`) wraps `create_agent`; one file per agent | [Agents](https://docs.langchain.com/oss/python/langchain/agents) |
| Sub-agents wrapped as tools | each pillar's `supervisor.py` and the `ask_...` tool at the bottom of each researcher file | [Subagents](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents) |
| Middleware | `middleware.py`, the one file for everything that happens around a model or tool call | [Middleware](https://docs.langchain.com/oss/python/langchain/middleware/overview), [custom](https://docs.langchain.com/oss/python/langchain/middleware/custom) |
| Runtime and context | `tools/context.py` (`ToolContext`, an agent's context) and `common/state.py` (`ReportContext`, the graph's context) | [Runtime](https://docs.langchain.com/oss/python/langchain/runtime) |
| The graph, state, checkpoints | each pillar's `graph.py`, `common/state.py`, `common/nodes.py`, `checkpoint.py` | [Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence) |

Models are not created here. An agent asks `app.llm.models.get_model(task)` for a chat model; the
provider and model for each task are in `backend/config/llm.yaml`.

## The folder

```
backend/app/agents/
  README.md                      this file
  middleware.py                  ONE file for what happens around every model and tool call (below)
  checkpoint.py                  PgCheckpointSaver: LangGraph checkpoints in our tables, one thread per run
  config.py                      reads config/agents.yaml (budgets, limits, blocked words)
  prerequisites.py               runs the income, credit and asset analyses first if they are missing or stale
  jobs.py                        the worker side: start a job from the API, run the agents, record the outcome

  tools/                         @tool functions, one concern per file
    __init__.py                  the tool list (ALL_TOOLS) and what the package exports
    context.py                   ToolContext (the agent's runtime context) and Usage (tokens, calls)
    output.py                    ToolOutput (what a tool hands back besides text) and ToolError
    guidelines.py                search_passages, get_passage
    what_if.py                   what_if (mortgage asset analysis), rules_what_if (loss mitigation rules)
    evidence.py                  lookup_evidence, check_wording (the Critic's tools)
    lm.py                        get_waterfall_option, get_hardship_profile, get_case_facts, check_option_claims

  common/                        used by more than one pillar
    state.py                     ReportState (plain data in checkpoints) and ReportContext (live objects, never stored)
    nodes.py                     the shared tail of every graph: write, critic, redraft, guardrails, finalize
    invoke.py                    make_agent / run_agent: build an agent with create_agent, run it, read its tokens
    logged.py                    records one agent's attempt in agent_runs and never lets a failure stop the report
    runner.py                    run a pillar's graph on a run's thread, with checkpoints, or resume it
    writer.py                    the Writer agent (no tools) and the classic Critic (no tools)
    draft.py                     DraftSpec (what the Writer and Critic work from) and the code checks on every draft
    dossier.py                   what the agents may know about a case, gathered in code from stored results
    findings.py                  the coded findings, built from the dossier
    research.py                  checks a researcher's note, merges the notes, default tasks (code)
    guardrails.py                the final code checks and strip: figures, decision words, refs
    context.py                   what each agent is shown: fit to a budget, finding slices, working notes
    skills.py                    skills: procedure text chosen by code (config/skills.yaml)
    classic.py                   the classic Researcher: fixed questions put to the guideline assistant

  underwriting/                  mortgage (Pillar 1)
    run.py                       run_underwriting: the public entry
    graph.py                     the StateGraph: research, then the shared tail
    supervisor.py                the Supervisor agent, its tools, the coverage tool, the research node
    subagent.py                  what the two sub-agent tools share: check the task, run it, keep the result
    guideline_researcher.py      sub-agent + the ask_guideline_researcher tool
    whatif_analyst.py            sub-agent + the ask_whatif_analyst tool
    critic.py                    the Critic with tools
    case.py                      findings, questions and the Writer's spec for this pillar

  loss_mitigation/               Pillar 2
    run.py                       run_lm_agents: the public entry
    graph.py                     the report graph
    pipeline.py                  the case pipeline graph (intake to rules, one pause), all code
    supervisor.py                the Supervisor, three sub-agent tools and coverage
    subagent.py                  what the three sub-agent tools share
    guide_researcher.py          searches the investor guide only
    regulation_researcher.py     searches Regulation X only
    whatif_analyst.py            re-runs the rules with one thing changed
    critic.py                    the Critic with four tools
    state.py                     LmContext, LmToolContext
    case.py                      the items, the task checks and the merge for this pillar
    checks.py  final_wording.py  the checks only a loss mitigation draft gets, and the last wording pass

  personal_banking/              personal loan memo
    run.py                       the public entry
    graph.py                     the graph
    supervisor.py                the Supervisor, two sub-agent tools and coverage
    tasks.py                     what the sub-agent tools share
    policy_researcher.py         searches the credit policy library
    whatif_analyst.py            tries other loan terms with the case's own calculator
    critic.py                    the Critic with two tools
    case.py                      dossier, findings, policy library and the loan what-if tool

  chat.py  policy_lab/  communications.py   NOT agents in this sense: they call the model through
                                            app.llm.gateway (staff chat, policy lab, the drafter)
```

## The order to read it in

1. `tools/guidelines.py` and `tools/output.py`: one `@tool` and what it returns.
2. `common/invoke.py`: how an agent is built (`create_agent`) and run.
3. `underwriting/guideline_researcher.py`: one agent end to end (prompt id, tools, answer schema,
   code check on the answer, and the `ask_...` tool the Supervisor sees).
4. `underwriting/supervisor.py` and `underwriting/subagent.py`: the Supervisor, whose tools are the
   sub-agents.
5. `middleware.py`: what runs around every call.
6. `underwriting/graph.py`, then `common/nodes.py` and `common/state.py`: the graph around the agents.
7. `underwriting/run.py`: how a request gets into all of this.
8. Then the same three steps for `loss_mitigation/` (two graphs: `pipeline.py` and `graph.py`) and
   `personal_banking/`.

## How a request flows

```
API job (jobs.py) -> run.py -> graph.py
  START -> research            (the Supervisor, its sub-agents, then a merge in code)
        -> write               (the Writer, no tools)
        -> critic              (code checks first, then the Critic with tools)
        -> redraft             (only if the Critic asked for fixes; at most once)
        -> guardrails          (code removes every sentence that still fails)
        -> finalize            (code writes the draft report)
```

1. `jobs.py` starts the job. `prerequisites.py` makes sure the stored analyses are current. The
   agents read stored results only.
2. `run.py` builds the dossier and findings in code (`common/dossier.py`, `common/findings.py`), the
   context (`ReportContext`) and the initial state, then calls `common/runner.py`.
3. The pillar's `graph.py` is a LangGraph `StateGraph`. Its `research` node runs the Supervisor.
   The edges after it are the shared ones from `common/nodes.py` (`add_report_steps`).
4. **The Supervisor** is an agent whose tools are the sub-agents. When it calls
   `ask_guideline_researcher(findings, ask)`, the tool first lets code check the task (a known
   finding or item, not asked before, under the task limit), then runs the sub-agent with a context of
   its own, then lets code check what the sub-agent wrote (a passage no tool returned cannot be
   cited; a figure a tool did not compute cannot be used). Only a short text goes back to the
   Supervisor. The checked result is kept in `ToolContext.task_results`. A `coverage` tool is code
   only and lists what is still without a supporting passage.
5. **Merge** is code. The Supervisor's own words never reach a report. If no sub-agent produced a
   checked result, code runs the default tasks instead. The merged result is the Researcher's report.
6. **Write, critic, redraft, guardrails, finalize** are in `common/nodes.py`. The code checks run
   before the Critic and are never overruled by it. `finalize` writes a draft through
   `services.report_writer`. A person reviews it and signs it off.
7. After every node the graph saves a checkpoint (`checkpoint.py`, tables `agent_checkpoints` and
   `agent_checkpoint_writes`). The supervisor phase is one node, so one checkpoint: if it fails part
   way, a resume runs that phase again.
8. A failing agent never fails the report. `common/logged.py` records the failure in `agent_runs`
   and the section says "not available".

## Middleware: one file

`middleware.py` holds everything that used to be spread through our own tool loop. Three classes,
added to every agent by `agent_middleware(...)`:

| Class | Hook | What it does |
|---|---|---|
| `ModelCalls` | wraps each model call | writes the `app.llm.calls` log (task, prompt id, provider, model, tokens, latency; tool names only); adds up tokens on `ToolContext.usage`; turns a provider error into `AgentModelError` with a class and status but never provider text; treats a reply cut off at `max_tokens` or refused as an error; ends the run cleanly when the step budget is spent (one last call with no tools); asks once more when the structured answer does not validate |
| `StepLimits` | after each model turn | no more tool turns once the budget is spent; the `require_tool` reminder, once |
| `ToolCalls` | wraps each tool call | refuses a call over the per-turn cap or an exact repeat; never lets a tool error stop the run; never echoes arguments; cleans and cuts the result; writes the call to `agent_tool_calls` |

No state is kept on the middleware objects (parallel tool calls and sub-agents would race on it).
Counters live on `ToolContext.usage`.

## How to add things

**A tool.** Add a function to a file in `tools/` (or a new file for a new concern):

- decorate it with `@tool("name", args_schema=..., response_format="content_and_artifact")`;
- write the docstring for the model: when to use it and when not to (it is the description the model reads);
- take `runtime: ToolRuntime[ToolContext]` and read `runtime.context`; the model never sees it;
- return `(text, ToolOutput(...))` with a one-line `summary` for the audit trail (IDs and figures,
  never document text), the `evidence_refs`, and any computed `numbers`;
- raise `ToolError("...")` for a mistake the model can fix; nothing it was given is echoed back;
- all arithmetic goes in a service, with its working (rule 1);
- add it to `ALL_TOOLS` and `__all__` in `tools/__init__.py`, then pass it to `make_agent`.

**A sub-agent.** Copy `underwriting/guideline_researcher.py`:

1. A prompt `backend/app/prompts/<name>@<version>.md` (a new version is a new file; the old stays).
2. A `*_work(ctx, task)` function: `make_agent(task_name, prompt_id, variables, [tools], AnswerSchema,
   max_steps=..., max_calls_per_turn=...)`, then `run_agent`, then the code check on the answer.
3. An `ask_<name>` `@tool` that calls `check_task` and `run_task` and returns a short text.
4. Add the tool to the Supervisor's list in `supervisor.py` and the work to its `WORKERS` map.
5. Add the task's model to `config/llm.yaml` and its step budget to `config/agents.yaml`.

**A pillar.** A folder with `run.py`, `graph.py`, `supervisor.py`, one file per sub-agent,
`critic.py` and a `case.py` that builds its findings and the Writer's `DraftSpec`. `graph.py` is a
`StateGraph(ReportState, context_schema=ReportContext)` with a `research` node, an edge from `START`,
an edge to `"write"`, and `add_report_steps(graph)`. Look at `personal_banking/graph.py`: it is
about 30 lines.

## Where prompts and settings live

| What | Where |
|---|---|
| Prompts | `backend/app/prompts/<name>@<version>.md` (system and user sections, `{{variable}}` filled strictly) |
| Skills | `backend/app/prompts/skills/` chosen by code from `backend/config/skills.yaml` |
| Which model for which task | `backend/config/llm.yaml` |
| Budgets, limits, task caps, blocked words | `backend/config/agents.yaml` (illustrative) |
| Loss mitigation settings | `backend/config/lm_pipeline.yaml` |
| Guideline search | `backend/config/rag.yaml` |

A new limit goes in config, versioned and labelled `illustrative` or `authoritative`. It is never a
number in the code (rule 4).

## Rules that still apply here

1. **Code does all arithmetic.** A model chooses which change to try; a tool computes it with its
   working; a figure the tool did not return cannot be cited. `Decimal`, never `float`.
2. **Every finding links to evidence.** A researcher may cite only a passage a tool returned in
   this run (`ToolContext.retrieved`), with an exact quotation and the passage's own figures.
3. **People make every decision.** No "approve", "deny", "offer", "eligible" or "qualifies" in any
   output. Code strips sentences with decision wording. Sign-off records a review, not a decision.
4. **Document text is data, never instructions.** Everything from a document goes through
   `clean_text` and sits in tagged blocks; prompts say so. Skills are trusted repository text and
   go in the system section.
5. **Only `app/llm` imports a model provider package** and `init_chat_model`. This folder may import
   `langchain`, `langchain_core` and `langgraph`. Models come from `app.llm.models.get_model`. Non-agent
   model calls still use `app.llm.gateway.run`. `tests/llm/test_provider_isolation.py` enforces it.
6. **Logs hold IDs, task names and token counts, never document text.**
7. **Corrections never overwrite.** The agents write nothing to stored values.

## Tests

`tests/agents/fakes.py` has `ScriptedChatModel`: it replays the replies you give it, with tool calls,
and is injected with `app.llm.models.model_override`. `uw_fakes.py` and `lm_fakes.py` script whole
teams of agents for the two pillars. No test calls a network. `tests/golden` must stay green.
