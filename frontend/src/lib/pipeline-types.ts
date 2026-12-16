// The loss mitigation pipeline as the screens see it (contracts/openapi.yaml: PipelineOut,
// PipelineEventPage). The shapes are the contract's own; only the rule set is narrowed to the one the
// rule set banner takes.
import type { components } from "./api-types";
import type { RuleSet } from "./copilot-types";
import type { Job } from "./types";

type S = components["schemas"];

export type PipelineStageName = S["PipelineStage"];
export type PipelineStage = S["StageOut"];
export type StageStatus = PipelineStage["status"];
export type NextAction = S["NextActionOut"];
export type PipelineEvent = S["PipelineEventOut"];
export type PipelineEventPage = S["PipelineEventPage"];

export interface Pipeline {
  /** The newest pass; null before the first start. */
  run_id: string | null;
  /** The newest pipeline job: followed while it is queued or running. */
  job: Job | null;
  next_action: NextAction;
  /** The rule set of the investor on the loan record; null without one. */
  rule_set: RuleSet | null;
  stages: PipelineStage[];
}
