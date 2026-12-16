// The case communications as the screens see them (contracts/openapi.yaml: DraftListOut, DraftOut).
// The shapes are the contract's own; only the template's label is narrowed.
import type { components } from "./api-types";
import type { Job } from "./types";

type S = components["schemas"];

export type DraftType = S["DraftType"];
export type DraftState = S["DraftOut"]["state"];
export type DraftTypeInfo = S["DraftTypeOut"];
export type DraftSummary = S["DraftSummaryOut"];
export type DraftList = S["DraftListOut"];
export type DraftSection = S["DraftSectionOut"];
export type DraftCheck = S["DraftCheckOut"];
export type DraftAction = S["DraftActionOut"];
export type DraftHistoryEntry = S["DraftHistoryOut"];
export type ReleaseBlocker = S["DraftOut"]["release_blockers"][number];

export interface DraftTemplate {
  id: string;
  version: string;
  label: "illustrative" | "authoritative";
  settings_version: string;
}

export type Draft = Omit<S["DraftOut"], "template" | "job"> & { template: DraftTemplate | null; job: Job | null };

export interface DraftRelease {
  copy_text: string;
  notice: string;
  draft: Draft;
}

export interface DraftAccepted {
  job: Job;
  draft_id: string;
}
