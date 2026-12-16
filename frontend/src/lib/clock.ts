// Wording and reading helpers for the compliance clock screens.
import type { ComplianceClock, TimingDraftType, TimingItem, TimingStatus, TimingStep } from "./clock-types";
import { DRAFT_LABEL } from "./drafts";
import type { ChipTone } from "@/components/shared/flag-chip";

export const TIMING_STATUS_LABEL: Record<TimingStatus, string> = {
  not_computed: "Not computed",
  open: "Open",
  due_soon: "Due soon",
  overdue: "Past its date",
  dealt_with: "Dealt with",
};

export const TIMING_STATUS_TONE: Record<TimingStatus, ChipTone> = {
  not_computed: "neutral",
  open: "info",
  due_soon: "warning",
  overdue: "danger",
  dealt_with: "success",
};

const HELD: readonly TimingStatus[] = ["open", "due_soon", "overdue"];

export const stepLabel = (step: TimingStep, draftType: TimingDraftType): string =>
  step === "sign_off" ? "Recording your review" : `Release of: ${draftType ? DRAFT_LABEL[draftType] : "a communication"}`;

/** Whether this hold of the item is in force: the item is open and nobody has overridden it. */
export const inForce = (item: TimingItem, step: TimingStep, draftType: TimingDraftType): boolean =>
  HELD.includes(item.status) && item.holds.some((h) => h.step === step && h.draft_type === draftType && !h.overridden);

export const holdingItems = (clock: ComplianceClock, step: TimingStep, draftType: TimingDraftType): TimingItem[] =>
  clock.items.filter((item) => inForce(item, step, draftType));
