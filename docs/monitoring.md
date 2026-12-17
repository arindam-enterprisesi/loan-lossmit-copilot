# Monitoring

How live model work is watched: traces and scores go to LangSmith, where the charts and alerts are built.
All thresholds on this page are **illustrative**. They are demo values, not agreed service levels.

## What is sent

Tracing is on when `LANGSMITH_TRACING=true` (`.env.example` lists the other settings). A trace holds the prompts
and the answers in full, so it is only suitable for **synthetic data**. For real data set
`LANGSMITH_HIDE_INPUTS=true` and `LANGSMITH_HIDE_OUTPUTS=true`, or leave tracing off. Questions about imported
policy lab applications are never traced.

Each unit of work is one trace with the tag `work`:

| Trace name | Work |
| --- | --- |
| `work.underwriting_report` | Mortgage underwriting agents |
| `work.lm_recommendation` | Loss mitigation agents |
| `work.pl_memo` | Personal loan memo agents |
| `work.draft` | Case communication draft |
| `work.policy_advisor`, `work.policy_report`, `work.policy_extraction` | Policy lab jobs |
| `work.portfolio_chat`, `work.policy_chat` | Staff chat and policy lab chat |

## Scores

The checks that run in code report four numbers on each work trace (`backend/app/agents/scores.py`).
Lower is better. No text is sent with a score.

| Feedback key | Meaning |
| --- | --- |
| `checks_removed` | Sentences or items the checks removed or flagged |
| `decision_wording` | Of those, the ones with decision wording |
| `unverified_figures` | Of those, the ones with a figure the model was not given |
| `agent_failed` | 1 if a model step did not complete, else 0 |

A model step that fails is caught so that the job still finishes, so it does **not** show as an error in
LangSmith. Watch `agent_failed` for it.

Not scored yet: document classification and extraction, the hardship letter reader, income explanations and the
guideline assistant. Their model calls are traced.

## AI judge for writing quality

A second model (task `quality_judge` in `backend/config/llm.yaml`) reads a personal loan memo beside the facts it
was written from, and answers pass or fail with a reason, one call for each criterion:

| Feedback key | Question |
| --- | --- |
| `judge_supported_by_facts` | Is every statement shown by the facts? |
| `judge_clear_to_reader` | Does a credit officer understand each sentence on first reading? |
| `judge_no_implied_outcome` | Is the memo free of any hint about whether the application will go ahead? |

1 is a pass, so **higher is better**, unlike the four scores above. The prompt is
`backend/app/prompts/quality-judge@1.md`; the settings are in `backend/config/evaluation.yaml`.

The judge's grades are **not yet checked against a person**, so do not chart or alert on them yet. It runs in two
places:

- **Experiments.** `pl_underwriting run` and `local` add the three scores beside the code checks (`--no-judge`
  leaves them out).
- **Live memos.** The worker can judge a share of saved memos (trace `work.pl_judge`). The share is
  `live_sample_rate`, which is `"0"` (off) until the judge is trusted.

### Checking the judge

`data/evaluation/pl_memo_ratings.csv` holds memos with their facts and no judge verdict.

1. For each row, read `facts` and `memo`, and write `pass` or `fail` under each of the three criteria. `comment`
   is for your own notes. Keep the file as CSV (UTF-8).
2. From `backend/`, grade the same rows with the judge and compare:

   ```bash
   uv run python -m app.evaluation.judge agreement --sheet ../data/evaluation/pl_memo_ratings.csv
   ```

3. The command prints the agreement for each criterion and every row where the two differ. The target is 0.85 on
   at least 30 rated rows (illustrative).
4. Where the judge is wrong, change the prompt as a new version (`quality-judge@2.md`, and `PROMPT` in
   `app/evaluation/judge.py`) and run the same sheet again.
5. When all three reach the target, set `live_sample_rate` and add the charts.

There are only three demo cases, so the rows resemble each other. Agreement on them says little about memos of a
different shape.

To write a new sheet (it does not overwrite one that exists):

```bash
uv run python -m app.evaluation.judge sheet --out <path>.csv --repetitions 10
```

## Charts

The environment's **Monitoring** page already charts runs, latency, errors and tokens. Add one dashboard for the
scores: **Dashboards** → **+ Dashboard**, named `Copilot quality`, then **+ Chart** for each row. Data source:
**Tracing**, agent `mortgage`, the environment to watch.

| Chart name | Metric | Aggregation |
| --- | --- | --- |
| Model steps failed | Feedback: `agent_failed` | Average |
| Decision wording caught | Feedback: `decision_wording` | Average |
| Unverified figures caught | Feedback: `unverified_figures` | Average |
| Removed by checks | Feedback: `checks_removed` | Average |

## Alerts

**Monitoring** → **Alerts** → **+ Alert**, once for each environment to watch. Send them to a Slack channel or a
webhook.

| Alert | Metric type | Condition | Window |
| --- | --- | --- | --- |
| Errors | Errors, percent | `>=` 10 | 60 minutes |
| Slow work | Latency, filtered to tag `work` | `>=` 180 seconds | 60 minutes |
| Model steps failing | Feedback score `agent_failed` | `>=` 0.2 | 60 minutes |
| Decision wording rising | Feedback score `decision_wording` | `>=` 1 | 60 minutes |

With demo traffic a window holds very few runs, so a single bad run can raise an alert. Tune the thresholds once
there is real volume.

## Checking it works

1. Start the API and the worker with tracing on. The worker log says `LangSmith tracing on`.
2. Run the agents on a demo case.
3. In LangSmith, open the trace named `work.…` and look at its feedback: the four keys above.

## Live evaluations in CI

`.github/workflows/ai-eval.yml` runs every Monday at 03:00 UTC and on demand (**Actions** → **AI evaluation** →
**Run workflow**). It calls real models, so it costs money and its results vary. It never runs on a pull request
and never blocks one. GitHub offers these two triggers only once the file is on `main`.

It runs the live model tests (`pytest -m live`), loads the demo cases into a database and an S3 stand-in that live
only on the runner, then syncs the `pb-underwriting-agent` dataset and runs the experiment. The mean of each score
is in the run's summary; the full results are in LangSmith under **Datasets & Experiments**. Its traces go to the
`development` environment, apart from the demo's.

The run fails if a live test fails or a case cannot run. A low score does not fail it.

Add these under **Settings** → **Secrets and variables** → **Actions**:

| Secret | What it is |
| --- | --- |
| `AWS_REGION` | Region that serves the Bedrock models |
| `AWS_ROLE_ARN` | Role GitHub may assume (preferred: no long-lived keys) |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Only if there is no role |
| `LANGSMITH_API_KEY` | Key for the LangSmith workspace |

The AWS identity needs only permission to invoke the Bedrock models in `backend/config/llm.yaml`. If the LangSmith
workspace is not on the default address, add a repository **variable** `LANGSMITH_ENDPOINT`.
