// Intake without a backend: Angela's simulated loan record (data/synthetic) and the dates a person
// records, with the same refusals as backend/app/services/case_events.py. It works out no date.
import { ApiError } from "@/lib/api-error";
import type { RuleSet } from "@/lib/copilot-types";
import type { CaseEvent, CaseEventRequest, Intake, IntakeLoanRecord } from "@/lib/intake-types";
import { EVENT_KINDS } from "@/lib/intake-types";

const ANGELA_LOAN: IntakeLoanRecord = {
  id: "a0000000-0000-4000-8000-000000000001",
  loan_number: "8800412271",
  investor: "Sample Investor A",
  months_delinquent: 3,
  arrears_amount: "5160.00",
  next_due_date: "2026-11-01",
  currency_code: "USD",
  source: "synthetic",
  source_label: "Simulated servicing record (demo data)",
};
const RECORDED_BY = { id: "a0000000-0000-4000-8000-000000000002", name: "Demo Specialist" };

export function buildIntake(hasLoanRecord: boolean, ruleSet: RuleSet, events: CaseEvent[]): Intake {
  const ordered = EVENT_KINDS.flatMap((kind) => events.filter((e) => e.kind === kind));
  return {
    loan_record: hasLoanRecord ? ANGELA_LOAN : null,
    rule_set: hasLoanRecord ? ruleSet : null,
    rule_set_source: hasLoanRecord ? "Chosen for the investor on the loan record by the pipeline settings (illustrative)." : null,
    message: hasLoanRecord ? null : "This case has no loan record, so no investor or rule set is assumed.",
    events: ordered,
  };
}

/** The case's values after recording or correcting one. Earlier values are kept. */
export function addEvent(events: CaseEvent[], request: CaseEventRequest, id: string, at: string): CaseEvent[] {
  const reason = request.reason?.trim() || null;
  if (!request.corrects) {
    if (events.some((e) => e.kind === request.kind)) {
      throw new ApiError(409, "A value of this kind is already recorded. Correct it and give a reason.");
    }
  } else {
    const earlier = events.find((e) => e.id === request.corrects && e.kind === request.kind);
    if (!earlier) throw new ApiError(422, "This case has no such value of that kind.");
    if (!earlier.current) throw new ApiError(409, "That value has already been corrected. Correct the current one.");
    if (!reason) throw new ApiError(422, "Say why the value is being corrected.");
  }
  const added: CaseEvent = {
    id,
    kind: request.kind,
    event_date: request.event_date,
    corrects: request.corrects ?? null,
    reason: request.corrects ? reason : null,
    recorded_by: RECORDED_BY,
    recorded_at: at,
    current: true,
  };
  return [...events.map((e) => (e.id === request.corrects ? { ...e, current: false } : e)), added];
}
