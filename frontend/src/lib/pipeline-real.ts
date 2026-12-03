// Turns the backend's pipeline answers into the screens' shapes. It reshapes; it works nothing out.
import type { components } from "./api-types";
import type { RuleSet } from "./copilot-types";
import type { Pipeline } from "./pipeline-types";

export type RealPipeline = components["schemas"]["PipelineOut"];

/** The backend sends the label as text; anything it does not call authoritative is shown as illustrative. */
export const toRuleSet = (r: components["schemas"]["RuleSetOut"]): RuleSet => ({
  name: r.name,
  version: r.version,
  label: r.label === "authoritative" ? "authoritative" : "illustrative",
  banner: r.banner,
});

export function toPipeline(real: RealPipeline): Pipeline {
  return {
    run_id: real.run_id,
    job: real.job,
    next_action: real.next_action,
    rule_set: real.rule_set ? toRuleSet(real.rule_set) : null,
    stages: real.stages,
  };
}
