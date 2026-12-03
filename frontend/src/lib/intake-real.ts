// Turns the backend's intake answer into the screens' shape. It reshapes; it works nothing out.
import type { components } from "./api-types";
import type { Intake } from "./intake-types";
import { toRuleSet } from "./pipeline-real";

export type RealIntake = components["schemas"]["IntakeOut"];

export function toIntake(real: RealIntake): Intake {
  return { ...real, rule_set: real.rule_set ? toRuleSet(real.rule_set) : null };
}
