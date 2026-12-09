// Intake as the screens see it (contracts/openapi.yaml: IntakeOut, CaseEventIn). The shapes are the
// contract's own; only the rule set is narrowed to the one the rule set banner takes.
import type { components } from "./api-types";
import type { RuleSet } from "./copilot-types";

type S = components["schemas"];

export type CaseEventKind = S["CaseEventKind"];
export type CaseEvent = S["CaseEventOut"];
export type IntakeLoanRecord = S["IntakeLoanRecordOut"];

export interface CaseEventRequest {
  kind: CaseEventKind;
  /** YYYY-MM-DD, as a person entered it. */
  event_date: string;
  /** The current value of the same kind that this one replaces. */
  corrects?: string;
  /** Required with `corrects`. */
  reason?: string;
}

export interface Intake {
  /** Null without one: no investor is assumed. */
  loan_record: IntakeLoanRecord | null;
  rule_set: RuleSet | null;
  rule_set_source: string | null;
  /** Why there is no rule set. */
  message: string | null;
  /** By kind, each kind's values oldest first. */
  events: CaseEvent[];
}

export const EVENT_KINDS: readonly CaseEventKind[] = [
  "application_received",
  "application_complete",
  "earliest_unpaid_due_date",
  "foreclosure_sale_date",
  "first_foreclosure_filing",
];

export const EVENT_KIND_LABEL: Record<CaseEventKind, string> = {
  application_received: "Request for assistance received",
  application_complete: "Application complete",
  earliest_unpaid_due_date: "Earliest unpaid due date",
  foreclosure_sale_date: "Foreclosure sale date",
  first_foreclosure_filing: "First foreclosure filing",
};
