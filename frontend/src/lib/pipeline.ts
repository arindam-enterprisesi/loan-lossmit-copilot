// Words and tones for the pipeline screen. The backend decides every status and the next action.
import type { ChipTone } from "@/components/shared/flag-chip";
import { navHref } from "./nav";
import type { NextAction, PipelineStageName, StageStatus } from "./pipeline-types";
import type { Job, Pillar } from "./types";

export const STAGE_NAME: Record<PipelineStageName, string> = {
  intake: "Intake",
  documents: "Documents",
  hardship_reading: "Hardship letter reading",
  budget: "Budget",
  confirmation: "Confirmation",
  rules: "Rules and lender view",
  research: "Research",
  report: "Report",
};

export const STATUS_LABEL: Record<StageStatus, string> = {
  not_started: "Not started",
  running: "Running",
  done: "Done",
  out_of_date: "Out of date",
  waiting: "Waiting for you",
  blocked: "Blocked",
  failed: "Failed",
};

export const STATUS_TONE: Record<StageStatus, ChipTone> = {
  not_started: "neutral",
  running: "info",
  done: "success",
  out_of_date: "warning",
  waiting: "warning",
  blocked: "danger",
  failed: "danger",
};

/** What the running job is doing, in words. A queued job has no stage yet. */
export function pipelineJobLabel(job: Pick<Job, "stage" | "status"> | null): string {
  const stage = job?.stage;
  if (!stage) return job?.status === "queued" ? "Waiting to start" : "Starting";
  const name = STAGE_NAME[stage as PipelineStageName];
  return name ? `Working on: ${name}` : "Working";
}

export const jobActive = (job: Pick<Job, "status"> | null): boolean => job?.status === "queued" || job?.status === "running";

/** Where a person goes to do what the pipeline waits for. Null when it is done from this screen, or nothing is waiting. */
export function actionLink(action: NextAction, pillar: Pillar): { href: string; label: string } | null {
  if (action.kind === "confirm") return { href: navHref(pillar, "hardship-budget"), label: "Open Hardship and budget" };
  if (action.kind === "review") return { href: navHref(pillar, "recommendation"), label: "Open the recommendation" };
  if (action.kind === "provide") return { href: navHref(pillar, "document-intake"), label: "Open Document intake" };
  return null;
}

/** The button that starts or continues the pipeline, worded for what it will do. */
export const startLabel = (action: NextAction | null): string =>
  !action || action.kind === "start" ? "Start pipeline" : action.kind === "rerun" ? "Run again" : "Continue pipeline";
