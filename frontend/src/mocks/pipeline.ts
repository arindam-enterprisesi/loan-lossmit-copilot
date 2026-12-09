// The loss mitigation pipeline without a backend. It shows what the real one shows: the stages up to the
// confirmation, the wait for a person, then the rules and the report, and what a later change leaves out of
// date. It works nothing out: the figures on the other screens come from their own mocks. The stage wording
// follows backend/app/services/case_stages.py.
import { STAGE_NAME } from "@/lib/pipeline";
import type { NextAction, Pipeline, PipelineEvent, PipelineStage, PipelineStageName, StageStatus } from "@/lib/pipeline-types";
import type { RuleSet } from "@/lib/copilot-types";
import type { Job } from "@/lib/types";

/** The stages a first pass works through before it stops for a person. */
export const BEFORE_THE_PAUSE: readonly PipelineStageName[] = ["intake", "documents", "hardship_reading", "budget"];
/** The stages a pass works through once the four items are confirmed. */
export const AFTER_THE_PAUSE: readonly PipelineStageName[] = ["rules", "research", "report"];
const ORDER: readonly PipelineStageName[] = [...BEFORE_THE_PAUSE, "confirmation", ...AFTER_THE_PAUSE];

export const CONFIRM_MESSAGE = "Confirm or correct the hardship reason, onset, duration and intent.";
export const NO_LETTER = "No hardship letter has been read for this case.";

export interface MockPipelineRun {
  runId: string;
  /** The job working this run, or the last one that did. */
  jobId: string;
  /** Up to the confirmation, or from it to the report. */
  half: "to_pause" | "to_report";
  /** The case has no letter, so the pass stops at the reading. */
  noLetter: boolean;
}

export interface PipelineInput {
  run: MockPipelineRun | null;
  job: Job | null;
  /** All four items of the hardship profile are confirmed. */
  confirmed: boolean;
  /** Something the report rests on changed after it was written. */
  outOfDate: boolean;
  signedOff: boolean;
  ruleSet: RuleSet;
}

function statusOf(stage: PipelineStageName, input: PipelineInput): StageStatus {
  const { run, job } = input;
  if (!run || !job) return "not_started";
  const half = run.half === "to_pause" ? BEFORE_THE_PAUSE : AFTER_THE_PAUSE;
  const at = ORDER.indexOf(stage);
  if (at < ORDER.indexOf(half[0])) return "done";
  if (job.status === "queued" || job.status === "running") {
    if (!half.includes(stage) || job.status === "queued") return "not_started";
    const current = half.indexOf(job.stage as PipelineStageName);
    const mine = half.indexOf(stage);
    return mine < current ? "done" : mine === current ? "running" : "not_started";
  }
  if (run.noLetter) return stage === "hardship_reading" ? "blocked" : at < ORDER.indexOf("hardship_reading") ? "done" : "not_started";
  if (run.half === "to_pause") {
    if (BEFORE_THE_PAUSE.includes(stage)) return "done";
    if (stage === "confirmation") return input.confirmed ? "out_of_date" : "waiting";
    return "not_started";
  }
  return input.outOfDate && (stage === "research" || stage === "report") ? "out_of_date" : "done";
}

const OUTPUT: Partial<Record<PipelineStageName, NonNullable<PipelineStage["output"]>["type"]>> = {
  intake: "loan_record",
  documents: "analysis_run",
  hardship_reading: "analysis_run",
  budget: "analysis_run",
  confirmation: "hardship_profile",
  rules: "analysis_run",
  research: "analysis_run",
  report: "report",
};

function stagesOf(input: PipelineInput): PipelineStage[] {
  return ORDER.map((stage, i) => {
    const status = statusOf(stage, input);
    const finished = status === "done" || status === "out_of_date";
    return {
      stage,
      status,
      reason: status === "waiting" ? CONFIRM_MESSAGE : status === "blocked" ? NO_LETTER : null,
      output: finished ? { type: OUTPUT[stage]!, id: `e0000000-0000-4000-8000-00000000000${i + 1}` } : null,
      finished_at: finished ? (input.job?.updated_at ?? null) : null,
    };
  });
}

function nextActionOf(stages: PipelineStage[], input: PipelineInput): NextAction {
  if (input.job?.status === "queued" || input.job?.status === "running") return { kind: "none", message: "The pipeline is running." };
  if (!input.run) return { kind: "start", message: "Start the pipeline." };
  const first = stages.find((s) => s.status !== "done");
  if (!first) {
    return input.signedOff
      ? { kind: "none", message: "Nothing is waiting on you." }
      : { kind: "review", message: "Read the report and record your review." };
  }
  if (first.status === "waiting") return { kind: "confirm", message: CONFIRM_MESSAGE };
  if (first.status === "blocked") return { kind: "provide", message: first.reason ?? `${STAGE_NAME[first.stage]} needs something from you.` };
  if (first.status === "out_of_date") return { kind: "rerun", message: `${STAGE_NAME[first.stage]} is out of date. Start the pipeline to run it again.` };
  return { kind: "start", message: "Start the pipeline." };
}

export function buildPipeline(input: PipelineInput): Pipeline {
  const stages = stagesOf(input);
  return {
    run_id: input.run?.runId ?? null,
    job: input.job,
    next_action: nextActionOf(stages, input),
    rule_set: { ...input.ruleSet },
    stages,
  };
}

export const pipelineEvent = (action: string, role: string, summary: string, now: number): PipelineEvent => ({
  at: new Date(now).toISOString(),
  actor: { id: null, role },
  action,
  item: { type: action.startsWith("lm.stage_") ? "case_stage_record" : "job", id: null },
  summary,
});

/** What a finished half adds to the log, oldest first. */
export function finishedEvents(run: MockPipelineRun, now: number): PipelineEvent[] {
  const stages = run.half === "to_pause" ? (run.noLetter ? BEFORE_THE_PAUSE.slice(0, 2) : BEFORE_THE_PAUSE) : AFTER_THE_PAUSE;
  const done = stages.map((s) => pipelineEvent(`lm.stage_${s}`, "worker", `lm.stage_${s}: outcome done`, now));
  if (run.half === "to_report") return done;
  const [stage, outcome] = run.noLetter ? ["hardship_reading", "blocked"] : ["confirmation", "waiting"];
  return [...done, pipelineEvent(`lm.stage_${stage}`, "worker", `lm.stage_${stage}: outcome ${outcome}`, now)];
}

/** A page of events, newest first, as the backend pages them. `log` is oldest first. */
export function pageEvents(log: PipelineEvent[], cursor: string | null, limit: number): { events: PipelineEvent[]; next_cursor: string | null } {
  const newest = [...log].reverse();
  const from = cursor ? Number(cursor) : 0;
  const events = newest.slice(from, from + limit);
  return { events, next_cursor: from + limit < newest.length ? String(from + limit) : null };
}
