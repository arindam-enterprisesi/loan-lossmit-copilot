// The case communications without a backend: fixed sample text for Angela, shaped like the real answers.
// It checks nothing and writes nothing: the real backend builds the facts, calls the drafter and checks
// every word. The section layout follows backend/config/templates/lm.
import { NOT_SENT } from "@/lib/drafts";
import type { Draft, DraftSection, DraftType, ReleaseBlocker } from "@/lib/drafts-types";
import type { Job } from "@/lib/types";

const ITEM = "- Bank statements covering 2 months: No bank statement found for August 2026. October 2026 was found. Missing: August 2026.";
const CONTACT = "If you have questions, contact your mortgage servicer using the contact details on your mortgage statement.";
const DISCLOSURES = "Sample wording for demonstration only. Required disclosures are supplied by compliance before any letter is used.";

const section = (id: string, kind: DraftSection["kind"], title: string, text: string, max_chars: number | null = null): DraftSection => ({
  id,
  kind,
  title,
  text,
  max_chars,
  editable: kind === "free",
});

export function sampleSections(type: DraftType): DraftSection[] {
  const greeting = section("greeting", "facts", "Greeting", "Dear Angela Whitfield,");
  const closing = [section("contact", "fixed", "Contact", CONTACT), section("disclosures", "fixed", "Disclosures", DISCLOSURES)];
  if (type === "missing_document_request") {
    return [
      greeting,
      section("purpose", "fixed", "Purpose", "We are reviewing your request for mortgage assistance. To continue the review, we need the items listed below."),
      section("outstanding", "list", "What we still need", ITEM),
      section("why_needed", "free", "Why we need them", "The bank statement shows the income and expenses the review looks at.", 500),
      section("how_to_send", "free", "How to send them", "Please send complete, readable copies with every page of the statement included.", 400),
      ...closing,
    ];
  }
  if (type === "borrower_status_update") {
    return [
      greeting,
      section("status", "fixed", "Current status", "Your request for mortgage assistance is under review."),
      section("outstanding", "list", "Items we still need", ITEM),
      section("next_steps", "free", "What happens next", "A person will review the request once the listed items are received.", 400),
      ...closing,
    ];
  }
  return [
    section("snapshot", "facts", "Snapshot", "Case LM-0001: Angela Whitfield\nInvestor: Sample Investor A"),
    section("lender_view", "facts", "Lender view", "Foreclosure loss: 16,310.00\nModification expected cost: 13,893.00\nAdvantage of the modification: 2,417.00"),
    section("open_items", "list", "Open items", ITEM),
    section("overview", "free", "Overview", "A person should look at the open items next.", 900),
    section("compliance_notes", "free", "Compliance notes", "Check each listed point against the case facts.", 600),
  ];
}

export interface MockDraftVersion {
  version: number;
  origin: "generated" | "edited" | "regenerated";
  at: string;
  sections: DraftSection[];
}

export interface MockDraft {
  id: string;
  type: DraftType;
  jobId: string;
  versions: MockDraftVersion[];
  actions: { kind: "reviewed" | "released"; version: number; at: string }[];
}

export const MOCK_PERSON = "99999999-9999-4999-8999-999999999999";

/** The next version once a writing job ends, or after a person's edit. */
export function nextVersion(draft: MockDraft, origin: MockDraftVersion["origin"], at: string, change?: { id: string; text: string }): MockDraftVersion {
  const latest = draft.versions.at(-1);
  const base = origin === "generated" || !latest ? sampleSections(draft.type) : latest.sections;
  const sections = base.map((s) => (change && s.id === change.id ? { ...s, text: change.text } : { ...s }));
  return { version: (latest?.version ?? 0) + 1, origin: latest ? origin : "generated", at, sections };
}

export function draftView(draft: MockDraft, job: Job, outOfDate: boolean, held = false): Draft {
  const latest = draft.versions.at(-1);
  const writing = job.status === "queued" || job.status === "running";
  const recorded = draft.actions.filter((a) => a.version === latest?.version);
  const released = recorded.some((a) => a.kind === "released");
  const reviewed = recorded.some((a) => a.kind === "reviewed");
  const blockers: ReleaseBlocker[] = [];
  if (latest && !reviewed) blockers.push("not_reviewed");
  if (latest && outOfDate) blockers.push("out_of_date");
  if (latest && held) blockers.push("on_hold");
  return {
    id: draft.id,
    type: draft.type,
    state: !latest ? (writing ? "writing" : "failed") : released ? "released" : reviewed ? "reviewed" : "draft",
    writing,
    out_of_date: Boolean(latest) && outOfDate,
    version: latest?.version ?? null,
    borrower_facing: draft.type !== "case_summary",
    template: latest ? { id: `lm-${draft.type.replace(/_/g, "-")}`, version: "1", label: "illustrative", settings_version: "mock" } : null,
    sections: latest ? structuredClone(latest.sections) : [],
    facts: [],
    check_results: [],
    release_blockers: blockers,
    actions: draft.actions.map((a) => ({ ...a, by: MOCK_PERSON, current: a.version === latest?.version && !outOfDate })),
    history: draft.versions.map((v) => ({ version: v.version, origin: v.origin, by: v.origin === "edited" ? MOCK_PERSON : null, at: v.at })),
    job,
    notice: NOT_SENT,
  };
}

/** The text to copy, laid out as backend/app/services/drafts.py lays it out. */
export const copyText = (type: DraftType, sections: DraftSection[]): string =>
  sections.map((s) => (type === "case_summary" || s.kind === "list" ? `${s.title}\n${s.text}` : s.text)).join("\n\n");
