// Words and tones for the communications screen. The backend checks every draft and decides what may be
// recorded; nothing here does.
import type { ChipTone } from "@/components/shared/flag-chip";
import type { DraftCheck, DraftHistoryEntry, DraftState, DraftType, ReleaseBlocker } from "./drafts-types";
import type { Job } from "./types";

export const NOT_SENT = "The system does not send this document.";

export const DRAFT_ORDER: readonly DraftType[] = ["missing_document_request", "borrower_status_update", "case_summary"];

export const DRAFT_LABEL: Record<DraftType, string> = {
  missing_document_request: "Missing-document request",
  borrower_status_update: "Borrower status update",
  case_summary: "Internal case summary",
};

export const DRAFT_AUDIENCE: Record<DraftType, string> = {
  missing_document_request: "To the borrower: the items still needed, as the completeness checklist lists them.",
  borrower_status_update: "To the borrower: says only that the request is under review.",
  case_summary: "Internal: the stored results and open items in one place.",
};

export const STATE_LABEL: Record<DraftState, string> = {
  writing: "Being written",
  failed: "Not written",
  draft: "Draft",
  reviewed: "Reviewed",
  released: "Release recorded",
};

export const STATE_TONE: Record<DraftState, ChipTone> = {
  writing: "info",
  failed: "danger",
  draft: "neutral",
  reviewed: "info",
  released: "success",
};

export const BLOCKER_TEXT: Record<ReleaseBlocker, string> = {
  not_reviewed: "Mark this version reviewed before recording its release.",
  failed_checks: "A check on this version is still unresolved. Edit or draft the section again.",
  out_of_date: "The case has changed since this version was written. Draft it again.",
  on_hold: "An open timing item holds this release.",
  second_review_outstanding: "This letter waits for the second review of the recommendation.",
};

const CHECK_LABEL: Record<string, string> = {
  decision_wording: "Wording that reads as a decision",
  promise: "Reads as a promise or a prediction",
  unmatched_figure: "A figure that matches no stored result",
  unmatched_date: "A date that matches no stored result",
  changed_fixed_text: "Fixed text has changed",
  internal_only: "Holds something internal",
  option_named: "Names an assistance option",
  hypothetical: "Speaks of a what-if scenario",
  too_long: "Longer than this section allows",
  not_written: "Nothing has been written here",
};

export const checkLabel = (check: DraftCheck): string => CHECK_LABEL[check.check] ?? check.check.replace(/_/g, " ");

export const ORIGIN_LABEL: Record<DraftHistoryEntry["origin"], string> = {
  generated: "Drafted",
  edited: "Edited by a person",
  regenerated: "Drafted again",
};

export const draftJobLabel = (job: Pick<Job, "status"> | null): string => (job?.status === "running" ? "Writing the draft" : "Waiting to be written");
