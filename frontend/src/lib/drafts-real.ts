// Turns the backend's draft answers into the screens' shapes. It reshapes; it checks and writes nothing.
import type { components } from "./api-types";
import type { Draft, DraftRelease } from "./drafts-types";

export type RealDraft = components["schemas"]["DraftOut"];
export type RealDraftRelease = components["schemas"]["DraftReleaseOut"];

export function toDraft(real: RealDraft): Draft {
  const t = real.template;
  return {
    ...real,
    // The backend sends the label as text; anything it does not call authoritative is shown as illustrative.
    template: t ? { ...t, label: t.label === "authoritative" ? "authoritative" : "illustrative" } : null,
    job: real.job,
  };
}

export const toDraftRelease = (real: RealDraftRelease): DraftRelease => ({
  copy_text: real.copy_text,
  notice: real.notice,
  draft: toDraft(real.draft),
});
