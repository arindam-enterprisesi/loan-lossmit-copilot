# Underwriting agent: architecture

How the Underwriting copilot writes a draft report (Feature Design 6.5). Source: `backend/app/agents/underwriting/`
(`graph.py` the graph, `supervisor.py` and the sub-agent files), `common/nodes.py` (the steps after the research),
`prerequisites.py` (the analyses run first), `tools/` (the tools), `middleware.py` (what runs around every model and
tool call) and `backend/config/agents.yaml` (the settings). A map of the folder is `backend/app/agents/README.md`. The agents read stored results only and decide nothing: a
person reviews every condition and signs off.

## 1. The run, from the Run button to the report

```mermaid
flowchart TD
    UI["Frontend: Run copilot"] -->|"POST run, poll job"| API["API (FastAPI)"]
    API -->|"queue run_agents"| Q[("Redis queue")]
    Q --> W["Worker (arq)"]

    W --> PRE["ensure_inputs (code)<br/>run income, credit, assets<br/>if missing or stale"]
    PRE --> G

    subgraph G["LangGraph agent graph (checkpointed in Postgres)"]
        direction TB
        START(("start")) --> RESEARCH["research (one graph node, one checkpoint)"]
        RESEARCH -->|"agentic on"| SUPV["Supervisor agent: its tools are<br/>ask_guideline_researcher,<br/>ask_whatif_analyst and coverage (code)"]
        RESEARCH -->|"fixed questions"| RES["classic Researcher<br/>fixed questions"]
        RESEARCH -->|"re-run of Writer or Critic"| REUSE["reuse the stored research"]

        SUPV -->|"each sub-agent answer checked by code;<br/>no usable result: default tasks run"| MERGE["merge (code)<br/>Researcher report"]

        MERGE --> WRITE
        RES --> WRITE
        REUSE --> WRITE
        WRITE["write<br/>Writer (model)"] -->|"draft"| CRITIC["critic<br/>Critic (model + tools)"]
        WRITE -->|"no draft"| FIN
        CRITIC -->|"verdict: fix"| REDRAFT["redraft<br/>Writer, once"]
        CRITIC -->|"ok"| GUARD
        REDRAFT --> GUARD["guardrails (code)<br/>evidence, figures, wording, citations"]
        GUARD --> FIN["finalize (code)<br/>write report rows"]
        FIN --> DONE(("end"))
    end

    FIN --> DB[("Postgres<br/>reports, findings,<br/>conditions, agent runs")]
    DB -->|"latest report"| API
    API --> UI
    UI --> HUMAN["Underwriter: accept, edit or reject each condition, then sign off<br/>(records a review, not a decision)"]
```

## 2. Who calls what: agents, tools and data

```mermaid
flowchart LR
    subgraph AGENTS["Agents (create_agent; models from app.llm.models.get_model)"]
        SUP["Supervisor<br/>calls the sub-agents as tools,<br/>and a coverage check"]
        GR["Guideline researcher<br/>sub-agent"]
        WI["What-if analyst<br/>sub-agent"]
        WR["Writer<br/>drafts the report<br/>no tools"]
        CR["Critic"]
    end

    subgraph TOOLS["Tools (@tool; each agent gets only its own)"]
        T1["search_passages"]
        T2["get_passage"]
        T3["what_if"]
        T4["lookup_evidence"]
        T5["check_wording"]
    end

    GR --> T1
    GR --> T2
    WI --> T3
    CR --> T4
    CR --> T5

    T1 --> IDX[("Guideline index<br/>passages with IDs")]
    T2 --> IDX
    T3 --> AS[("Stored asset analysis<br/>no figure is stored or decided")]
    T4 --> DOS[("Case dossier<br/>stored results, checklist, flags")]
    T5 --> CODE["Code checks<br/>decision words, unverified figures"]

    SUP -. "tool call: which findings, what to ask" .-> GR
    SUP -.-> WI
    GR -. "passages cited by ID" .-> WR
    WI -. "scenarios with what_if refs" .-> WR
    WR -. "draft" .-> CR

    MW["middleware.py<br/>call log, tokens, safe errors,<br/>limits, tool audit"]
    GM["app.llm.models.get_model<br/>llm.yaml: provider, model,<br/>max_tokens per task"]
    AGENTS --> MW
    MW --> GM
    GM --> LLM["Model provider<br/>(Bedrock Converse by default)"]
```

## Notes

- **Code does the arithmetic.** `what_if` and every figure in the report come from stored calculations; the
  model only reads, labels and writes. `check_wording` and `guardrails` strip anything that is not a stored
  result or that reads as a decision.
- **Every finding links to evidence:** a document line, a guideline passage ID, a calculation ID or a rule ID.
- **Checkpoints.** Each step is saved in Postgres, so `resume` carries on from the last finished step. A step
  that fails inside an agent marks that part "not available" and the report still completes.
- **Supervisor phase.** It is one graph node, so a failure part way reruns that phase from its start. Code
  bounds it inside the tools: an unknown finding, a repeated task and a task over `graph.max_research_tasks` are
  refused.
- **Settings:** `graph.agentic_underwriting` (off: fixed questions, no Supervisor or sub-agents),
  `graph.max_research_tasks`, `graph.research_concurrency` (default tasks only; `graph.research_rounds` is no longer
  read) and the tool and context
  budgets in `backend/config/agents.yaml`. All are labelled `illustrative`.
- **Loss mitigation** has a graph and Supervisor of its own in the same shape (see
  [loss-mitigation-agent-architecture.md](loss-mitigation-agent-architecture.md)); it is not drawn here.
