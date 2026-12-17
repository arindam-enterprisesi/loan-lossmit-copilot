# Model routing: implementation plan

**Status:** steps 1 to 5 built and tried once with real answering models. **Date:** 17 Dec 2026.
**Asked for by:** manager: a model router in the AI copilots, with a "Use model routing" toggle.
**Feature Design:** see the "Model routing" section at the end of `feature-design.md`. `product-plan.md` does not cover it.

## 1. What we are building

A router that picks **Light** (cheap, fast) or **Standard** (stronger, costlier) for a piece of model work.

| Part | Who picks | How |
|---|---|---|
| Research and what-if sub-agents | Code | Run on Light. If a check fails, run once more on Standard. |
| Staff chat, policy lab chat, guideline assistant | A decision model, chosen in settings | Reads the question and picks before the answering model runs. |

Not in this plan: supervisor, writers, critic, extraction, classification, GCP, and local or datacenter answering models.

With the toggle off, the app behaves as it does today.

### Models

| Provider | Light | Standard |
|---|---|---|
| Bedrock (now) | Claude Haiku 4.5 | Claude Sonnet 4.6 |
| Gemini (later) | gemini-3.5-flash-lite | gemini-3.8-flash |

**Cost, plainly:** all of this runs on Haiku today, so routing on Bedrock cannot cost less than today. It buys better results on hard work. The saving is against running everything on Sonnet.

## 2. Flows

```
Sub-agent:   run on Light -> code checks -> passed: keep
                                         -> failed: run on Standard

Question:    decision model -> Light or Standard -> answering model -> code checks
             (failed, slow or unsure -> Standard)
```

## 3. Settings: `backend/config/routing.yaml` (new)

All values are illustrative and to be tuned (rule 4).

```yaml
version: "2026-12-17.1"
label: illustrative
enabled: false                  # server default; MODEL_ROUTING=true turns it on
tiers:
  bedrock:
    light:    {model: global.anthropic.claude-haiku-4-5-20251001-v1:0}
    standard: {model: global.anthropic.claude-sonnet-4-6, options: {effort: low}}
subagents:
  tasks: [guideline_researcher, regulation_researcher, whatif_analyst]
  redo_on: [error, nothing_found, removed_by_checks, budget_spent]
assistants:
  tasks: [portfolio_chat, policy_chat, guideline_answer]
  light_min_probability: 0.7    # below this, use Standard
  fallback_tier: standard
decider:
  use: d1_hosted                # which option below
  timeout_seconds: 3
  options:                      # all serve POST /v1/systemone
    d1_hosted:
      url: https://api.liquid.ai/decisions/v1/systemone
      model: d1.3
      key_env: LIQUID_API_KEY
    d1_local:
      url: http://127.0.0.1:8011/v1/systemone
      model: d1-omni-600m
    vela_local:
      url: http://127.0.0.1:8010/v1/systemone   # 8000 is already the API
      model: vela3.1-pico-150m
      key_env: DECIDER_API_KEY
```

## 4. Code changes

| File (under `backend/`) | Change |
|---|---|
| `app/llm/routing.py` (new) | Load the settings, apply a tier to a task's config, `route_question()` |
| `app/llm/decider.py` (new) | HTTP client for `POST /v1/systemone`: sends the option's model name and key, with a timeout |
| `app/llm/gateway.py` | `run()` and `step()` accept `tier` |
| `app/llm/models.py` | `get_model()` and `describe_model()` accept `tier` |
| `app/agents/common/invoke.py` | `make_agent()` accepts `tier` |
| `app/agents/tools/context.py` | `ToolContext` carries `routing` and `tier` |
| `app/agents/common/escalate.py` (new) | Run, check, redo once |
| `underwriting/subagent.py`, `personal_banking/tasks.py`, `loss_mitigation/subagent.py` (in `app/agents`) | Call the redo helper around each sub-agent |
| The sub-agent work functions (all three pillars) | Pass `tier=ctx.tier` to `make_agent()` |
| `app/agents/chat.py` | Choose once per question; used by both chats |
| `app/rag/answer.py` | Choose after retrieval (no passage still means no model call) |
| `app/settings.py` | `MODEL_ROUTING`. The decision model keys are read from `.env` under `app/llm`, like the provider keys |
| `pyproject.toml` | Move `httpx` to the main dependencies |

The model client stays under `app/llm` (rule 7).

### Sub-agent redo rules

- Redo **once**, when the call errored, nothing was found (no passage cited or no scenario), the checks removed something, or the step budget ran out.
- The redo gets a fresh context, so nothing retrieved by the first try carries over.
- Each try is its own row in the run log, with tier and reason in its output.
- Report a failure only if the **last** try failed.
- If the redo errors but the first try produced a checked result, keep the first result.
- A discarded what-if try still uses up scenario numbers, so kept scenarios may not start at 1. Test how this reads.

### Question routing rules

- The decision model gets the question and the previous exchange, with two described choices:

```json
{"state": "<previous exchange and question>",
 "questions": {"size": {"type": "choice",
   "instructions": "Which model should answer this request?",
   "criteria": {
     "light": "a look-up: a status, a count, a list, or one fact from one record or passage",
     "standard": "explains why, compares, combines several records or rules, or depends on earlier answers"}}}}
```

- Use Light only if `probabilities.light` is at least `light_min_probability`. Hosted d1 also returns a `confidence` field and vela does not, so we do not rely on it.
- One choice per question; every step of the chat loop uses it.
- If the chat's checks ask for a rewrite, the rewrite runs on Standard.
- If a Light guideline answer has no sentence left after the checks, try Standard once.
- Do not call the router when `PIPELINE_LLM=fake`.
- Log tier, reason, probability and time taken. Never log the question text.

## 5. The decision model

The model is a setting. Three are scored on the same questions (section 6), hosted d1.3 first.

| | d1.3, hosted | d1-omni-600M, local | vela3.1-pico-150m, local |
|---|---|---|---|
| Open source | No | No (LFM Open License v1.0) | Apache-2.0 according to its card |
| Cost | $0.02 per million input tokens, $2 free credit | Free below the licence threshold | Free |
| Question leaves the machine | Yes, to Liquid (US) | No | No |
| Download | None | 407 MB (Q8_0) | 613 MB, plus a container |
| Code from the download | None | None | Python files |

Links: [Liquid docs](https://docs.liquid.ai/lfm/models/d1), [vela card](https://huggingface.co/vllm-sr/vela3.1-pico-150m).

None has a published accuracy for Light-versus-Standard routing. The laptop (i3, 11.8 GB RAM, no GPU) has no published speed figure for either local model; vela's card reports 560 ms on a server CPU (4 threads).

### Hosted d1: synthetic data only

- Liquid's [terms](https://www.liquid.ai/terms) (30 Sep 2026) let it use submitted content for training. Its [data guide](https://docs.liquid.ai/api/guides/your-data.md) says zero-retention endpoints keep nothing, but does not say whether d1 is one.
- Send only made-up questions until the Liquid Console or Liquid confirms d1 is zero-retention and that this overrides the training term.
- It cannot be used in a customer datacenter.

### Local d1

The [licence](https://www.liquid.ai/lfm-license) does not cover commercial use when annual revenue is $10M or more, counting the whole corporate group. Confirm which side we and any customer are on before a POC.

Untested. Needs llama.cpp 0.7.0 or later (the general llama.cpp page says 0.8.0).

```powershell
winget install llama.cpp
llama-server -hf LiquidAI/d1-omni-600M-GGUF:Q8_0 -b 4096 -ub 4096 --host 127.0.0.1 --port 8011
```

**Why not Strands Decider 2B:** about 4.5 GB of base weights, seconds per decision on CPUs stronger than ours, its Ollama package needs an Apple silicon Mac, and no native Windows instructions.

### Run vela safely

The server runs Python files from the model download. The laptop holds API keys and AWS credentials, so:

1. Pin revision `8d64b784777d2cf7d5527a0edab769bc323c84c1`.
2. Read the `.py` files before running them.
3. Run it in a container with only the model folder mounted, read-only.
4. Publish on `127.0.0.1` only and set `DECISION_API_KEY`.

Untested sketch. Run from a folder outside the repo, and check disk space first (about 9 GB free).

```powershell
hf download vllm-sr/vela3.1-pico-150m --revision 8d64b784777d2cf7d5527a0edab769bc323c84c1 --local-dir vela
```

```dockerfile
FROM python:3.12-slim
# CPU build of torch: the default Linux build pulls several GB of GPU libraries.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir transformers==5.17.0 safetensors tokenizers huggingface_hub numpy
```

```powershell
docker build -t decider .
docker run --rm -p 127.0.0.1:8010:8000 -e DECISION_API_KEY -e HF_HUB_OFFLINE=1 -v "${PWD}/vela:/model:ro" decider python /model/vela3_server.py --model /model --host 0.0.0.0 --port 8000
```

## 6. Testing

### Unit tests (rule 9)

- Toggle off: same model and same calls as today.
- A tier changes the model in `get_model`, `run` and `step`.
- Each redo trigger; only the last failure is reported; the first result survives a failed redo.
- Decider timeout, bad reply or low probability gives Standard.
- One routing call per question; no call in fake mode.

### Is the decision model good enough?

1. Write at least 40 real questions in `data/evaluation/routing_questions.csv` (surface, question, previous exchange, expected tier), about half each tier.
2. Add `app/evaluation/router_eval.py`. Adjust the wording of the two choices on half the questions; score on the other half.
3. Compare with two simple alternatives: always Standard, and a keyword rule ("why", "compare" mean Standard).
4. Run all three decision models on the same questions, hosted d1.3 first. If more than one passes, keep a local one unless hosted is clearly better and its data terms are settled.

Proposed pass marks (illustrative):

| Measure | Pass |
|---|---|
| Agrees with your labels | at least 0.85 |
| Hard questions sent to Light | at most 0.10 |
| Against the keyword rule | better |
| Time per decision from the laptop, 95th percentile | at most 2 s |

This is a rough check with so few questions. If all three fail: try Claude Haiku as the chooser (same function), or a larger open model on a machine with a GPU.

### Do sub-agent redos pay off?

Run the personal loan memo experiment (`app/evaluation/pl_underwriting.py`) three ways: routing off, everything on Standard, routing on. Compare cost, share of tasks redone, check scores, time, and judge scores (the judge is not yet checked against a person).

### Results so far (17 Dec 2026)

Hosted d1.3 passed. Score half (21 questions): agreement 1.00, no hard question sent to Light, 95th percentile 0.86 s, against 0.67 for the keyword rule. Tune half: 19 of 19, so the wording was not changed. The questions and labels are not yet checked by a second person, and some hard questions reached 0.63 of the 0.70 needed for Light.

### Real run (17 Dec 2026)

Real Claude models on Bedrock, a separate test database, synthetic data. One run of each, so it shows the flow works, not how often it goes right.

- **Questions, toggle on (9, across the three assistants):** all got an answer and a tier. Light for two counts or statuses in staff chat and one in policy lab chat; Standard for the other six, including a short guideline question ("How is overtime income evaluated?", p(light) 0.61).
- **Toggle off:** every answer came from Haiku and the decision model was not called.
- **Personal loan memo, toggle on:** of three guideline lookups, one passed on Light and two were redone on Standard (checks removed something; step budget spent). The what-if task passed on Light. Supervisor, writer and critic stayed on Haiku.
- **Cost:** that memo used about 2.5 times the list-price cost of the unrouted one (about $0.19 against $0.08, estimated from tokens).
- **Browser:** the toggle stayed ticked after a reload and a question was routed. The policy lab screen once failed to load with server errors (database connection dropped on a loaded laptop; cause not confirmed).
- **Not done:** the three-way retry measurement.

### Local models (17 Dec 2026)

Both local models **failed** the pass marks. Same wording and 0.70 threshold, on a loaded laptop.

| Model, half | Agreement | Hard sent to Light | p95 | Keyword rule's agreement |
|---|---|---|---|---|
| d1-omni-600M, tune (19) | 0.68 | 0.22 | 1.76 s | 0.79 |
| d1-omni-600M, score (21) | 0.62 | 0.09 | 1.13 s | 0.67 |
| vela pico, tune (19) | 0.74 | 0.11 | 1.34 s | 0.79 |
| vela pico, score (21) | 0.76 | 0.09 | 0.88 s | 0.67 |

- Most mistakes send easy questions to Standard, which costs money but not quality. Moving the threshold alone is unlikely to fix it.
- A cold vela model misses the 3 s limit: the first call took 23.6 s, and the container took about 6 minutes to be ready. Real use would need a warm-up call at start.
- The d1-omni download is about 670 MB, not 407 MB (it also pulls a second file). llama-server runs it without an API key.
- Stay with hosted d1.3 for made-up data. No local choice is good enough yet.

### How it was built where it differs from above

- The person's choice travels in `app.llm.routing.routing_choice`, not as an argument through every function.
- The request field is optional: the toggle sends `use_model_routing=true` when on and nothing when off, so the server setting still applies. The agent-run endpoints take it as a query parameter.
- It also covers the loss mitigation recommendation and pipeline starts, which run agents.
- The toggle is in both staff sidebars (`frontend/`, Amogh to review).
- With routing on and no working decision model key, questions go to Standard, which costs more.

## 7. Order of work, one PR each

0. **First:** commit and merge the monitoring work. It is uncommitted and touches `chat.py`, the run files and `llm.yaml`.
1. Settings and `tier` support. No behaviour change.
2. Sub-agent redo. Measure.
3. Decision model client and router evaluation: hosted d1.3 (needs a Liquid API key), then the two local models. **Stop here if none passes.**
4. Routing in the two chats and the guideline assistant.
5. The toggle:
   - Contract PR first (rule in `CLAUDE.md`): `use_model_routing` on the chat, guideline, policy chat and agent-run requests.
   - Pass it to the worker as a job argument and record it in the audit entry. No database migration.
   - Runs that start by themselves use the server setting.
   - UI toggle: Amogh (`frontend/`).

## 8. Open items

- **Raj's router code** is not in this repo or workspace. Get it and compare before step 1.
- Confirm Sonnet 4.6 is still enabled on the AWS account.
- Ask Liquid, or check the Console, whether d1 is zero-retention.
- Check the revenue threshold in Liquid's licence against our company group and any POC customer.
- **Customer datacenter, later:** tiers are set per installation, and nothing may fall back to the cloud.
- **GCP, later:** add Gemini tiers, remove `temperature` for Gemini, send `thinking_level`.
