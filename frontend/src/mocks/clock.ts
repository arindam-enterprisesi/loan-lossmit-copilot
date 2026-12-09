// The compliance clock without a backend. It works out no date: it holds the worked sample dates for the
// demo's own recorded values only, and says so for any other. Refusals follow
// backend/app/services/timing_runs.py.
import { ApiError } from "@/lib/api-error";
import type { ComplianceClock, HoldOverrideRequest, TimingItem } from "@/lib/clock-types";
import type { CaseEvent, CaseEventKind } from "@/lib/intake-types";

export const CLOCK_NOTICE = "Not legal advice; confirm with your compliance team.";
const PERSON = { id: "a0000000-0000-4000-8000-000000000002", name: "Demo Specialist" };
const NOTHING_RECORDED = "The date this rule counts from has not been recorded.";
const NO_SAMPLE = "The demo data holds a worked date only for its own sample dates. The backend computes others.";
const CHECK_SALE = "Check whether a sale is scheduled.";

interface Rule {
  id: string;
  title: string;
  passage: string;
  event: CaseEventKind;
  saleMatters: boolean;
  holds: Pick<TimingItem["holds"][number], "step" | "draft_type">[];
  sample?: { from: string; due: string; working: string };
}

const RULES: Rule[] = [
  {
    id: "acknowledge_application",
    title: "Acknowledge receipt of the request and say whether it is complete",
    passage: "reg-x-1024-41.b",
    event: "application_received",
    saleMatters: true,
    holds: [{ step: "release", draft_type: "borrower_status_update" }],
    sample: {
      from: "2026-10-14",
      due: "2026-10-21",
      working: "5 days after 2026-10-14, leaving out Saturdays, Sundays and legal public holidays: 2026-10-15, 2026-10-16, 2026-10-19, 2026-10-20, 2026-10-21. Due 2026-10-21.",
    },
  },
  {
    id: "referral_not_before_limit",
    title: "Referral not before delinquency passes the limit",
    passage: "reg-x-1024-41.f",
    event: "earliest_unpaid_due_date",
    saleMatters: false,
    holds: [],
    sample: { from: "2026-08-01", due: "2026-11-29", working: "2026-08-01 + 120 calendar days = 2026-11-29" },
  },
  {
    id: "evaluate_complete_application",
    title: "Evaluate a complete application and give written notice",
    passage: "reg-x-1024-41.c",
    event: "application_complete",
    saleMatters: true,
    holds: [],
  },
];

export type MockTimingAction = TimingItem["actions"][number] & { itemId: string };

export function buildClock(isAngela: boolean, events: CaseEvent[], actions: MockTimingAction[], today: string): ComplianceClock {
  const current = (kind: CaseEventKind) => events.find((e) => e.kind === kind && e.current);
  const sale = current("foreclosure_sale_date");
  const items = RULES.map((rule): TimingItem => {
    const from = current(rule.event);
    const sample = from && rule.sample?.from === from.event_date ? rule.sample : null;
    // A new recorded value is a new item, so an earlier action does not carry over.
    const id = `timing-${rule.id}-${from?.id ?? "none"}`;
    const done = actions.filter((a) => a.itemId === id);
    return {
      id,
      rule_id: rule.id,
      title: rule.title,
      passage_id: rule.passage,
      label: "illustrative",
      due_date: sample?.due ?? null,
      working: sample?.working ?? (from ? NO_SAMPLE : NOTHING_RECORDED),
      status: done.some((a) => a.kind === "dealt_with") ? "dealt_with" : sample ? "open" : "not_computed",
      holds: rule.holds.map((h) => ({ ...h, overridden: done.some((a) => a.step === h.step && a.draft_type === h.draft_type) })),
      actions: done.map(({ kind, step, draft_type, reason, by, at }) => ({ kind, step, draft_type, reason, by, at })),
      facts_to_check: rule.saleMatters && !sale ? [CHECK_SALE] : [],
    };
  });
  return { date_in_use: isAngela ? "2026-10-16" : today, date_source: isAngela ? "reference_date" : "today", notice: CLOCK_NOTICE, message: null, items };
}

/** The action to add, after the same refusals the backend makes. */
export function timingAction(clock: ComplianceClock, itemId: string, reason: string, at: string, override?: HoldOverrideRequest): MockTimingAction {
  const item = clock.items.find((i) => i.id === itemId);
  if (!item) throw new ApiError(404, "This case has no such timing item.");
  if (!reason.trim()) throw new ApiError(422, "Say why.");
  const already = new ApiError(409, "This has already been recorded for the item.");
  const draftType = override?.draft_type ?? null;
  if (!override) {
    if (item.status === "dealt_with") throw already;
  } else {
    const hold = item.holds.find((h) => h.step === override.step && h.draft_type === draftType);
    if (hold?.overridden) throw already;
    if (!hold || item.status === "not_computed" || item.status === "dealt_with") throw new ApiError(422, "This item does not hold that step.");
  }
  return { itemId, kind: override ? "hold_override" : "dealt_with", step: override?.step ?? null, draft_type: draftType, reason: reason.trim(), by: PERSON, at };
}
