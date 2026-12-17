// The borrower portal, the staff dashboard and case page, and the chat. These screens work only
// against the real backend. Figures arrive as text from the server and are shown as they came.
import { sessionEnded } from "./api";
import { ApiError } from "./api-error";
import { routedBody, routedPath } from "./model-routing";

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const form = typeof FormData !== "undefined" && body instanceof FormData;
  const res = await fetch(`/api/proxy${path}`, {
    method,
    cache: "no-store",
    // No Content-Type for a file upload: the browser sets the multipart boundary itself.
    headers: body === undefined || form ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : form ? (body as FormData) : JSON.stringify(body),
  });
  if (!res.ok) {
    if (res.status === 401) sessionEnded.redirect();
    const problem = (await res.json().catch(() => ({}))) as { message?: string; code?: string };
    throw new ApiError(res.status, problem.message ?? `The server answered ${res.status}.`, problem.code);
  }
  return (await res.json()) as T;
}

// --- shared shapes ------------------------------------------------------------------------------

export type Kind = "personal_loan" | "mortgage" | "hardship";
export type Answers = Record<string, unknown>;

export interface Letter {
  body: string;
  at: string;
}

export interface Figure {
  name: string;
  value: string;
  unit: string;
  working: string;
}

export interface RuleResult {
  rule_id: string;
  title: string;
  status: "within" | "review" | "exception" | "outside" | "prohibited" | "cannot_check";
  detail: string;
  clause: string;
  passages?: Passage[];
}

/** The text behind a rule's clause. `quoted` lines are the policy's own words. */
export interface Passage {
  ref: string;
  source: string;
  heading: string;
  lines: string[];
  quoted: boolean;
  withheld: number;
}

export interface Terms {
  amount: string | null;
  term_months: number | null;
  annual_rate?: string;
  instalment?: string | null;
  total_repayable?: string | null;
}

// --- borrower -----------------------------------------------------------------------------------

export interface PortalOptions {
  products: Record<Kind, { label: string; currency: string }>;
  consents: { key: string; wording: string }[];
}

export interface BorrowerApplication {
  id: string;
  case_ref: string;
  kind: Kind;
  label: string;
  currency: string;
  status: string;
  status_label: string;
  amount: string | null;
  term_months: number | null;
  purpose: string | null;
  answers: Answers;
  consents_given: string[];
  documents: {
    id: string;
    file_name: string;
    type: string | null;
    status_label: string;
    state: "reading" | "unreadable" | "type_needed" | "accepted" | "not_needed" | null;
    message: string | null;
  }[];
  /** Too old, expired or not enough: they can be sent anyway, for a person to check. */
  warnings: { key: string; message: string }[];
  still_needed: { key: string; label: string; types: string[]; provided: boolean }[];
  missing_to_submit: string[];
  request: string | null;
  messages: Letter[];
  letters: Letter[];
  revised_terms: { requested: Terms; revised: Terms; note: string; answer_by: string | null } | null;
  can_withdraw: boolean;
}

export const portalApi = {
  options: () => send<PortalOptions>("GET", "/borrower/options"),
  list: () => send<{ items: BorrowerApplication[] }>("GET", "/borrower/applications"),
  start: (kind: Kind) => send<{ id: string }>("POST", "/borrower/applications", { kind }),
  get: (id: string) => send<BorrowerApplication>("GET", `/borrower/applications/${id}`),
  save: (id: string, body: { answers: Answers; amount: string | null; term_months: number | null; purpose: string | null }) =>
    send<BorrowerApplication>("PUT", `/borrower/applications/${id}/answers`, body),
  consent: (id: string, keys: string[]) => send<BorrowerApplication>("POST", `/borrower/applications/${id}/consents`, { keys }),
  upload: (id: string, file: File, replaces?: string) => {
    const body = new FormData();
    body.append("file", file);
    if (replaces) body.append("replaces", replaces);
    return send<BorrowerApplication>("POST", `/borrower/applications/${id}/documents`, body);
  },
  submit: (id: string, sendAnyway = false) =>
    send<BorrowerApplication>("POST", `/borrower/applications/${id}/submit`, { send_anyway: sendAnyway }),
  setType: (id: string, documentId: string, docType: string) =>
    send<BorrowerApplication>("PUT", `/borrower/applications/${id}/documents/${documentId}/type`, { doc_type: docType }),
  requestAnswered: (id: string) => send<BorrowerApplication>("POST", `/borrower/applications/${id}/request-answered`),
  withdraw: (id: string) => send<BorrowerApplication>("POST", `/borrower/applications/${id}/withdraw`),
  respond: (id: string, accept: boolean) =>
    send<BorrowerApplication>("POST", `/borrower/applications/${id}/revised-terms`, { accept }),
};

// --- staff --------------------------------------------------------------------------------------

export interface CaseRow {
  id: string;
  case_ref: string;
  title: string;
  pillar: "underwriting" | "loss_mitigation";
  product: "mortgage" | "personal_loan";
  kind: Kind;
  currency: string;
  source: string;
  status: string;
  status_label: string;
  borrower_names: string[];
  last_activity_at: string;
  lane?: string | null;
  open_flags?: number;
}

export interface Dashboard {
  cards: {
    key: "mortgage_underwriting" | "loss_mitigation" | "personal_loan";
    label: string;
    currency: string;
    total: number;
    needing_attention: number;
    by_status: Record<string, number>;
    oldest_waiting: { id: string; case_ref: string; days: number } | null;
  }[];
  recent: CaseRow[];
  personal_banking: {
    lanes: Record<string, number>;
    outcomes: Record<string, number>;
    files: number;
    files_with_a_reviewed_exception: number;
    portfolio: {
      debt_ratio_spread: { band: string; files: number }[];
      limits: { label: string; value: string | null; working: string | null; limit: string | null; over: boolean }[];
    };
  };
}

export interface Assessment {
  pack_version: string;
  label: string;
  lane: string;
  grade: string | null;
  figures: Figure[];
  rules: RuleResult[];
  comparisons: { key: string; label: string; declared: string | null; documented: string | null; status: string }[];
  pending_checks: string[];
  second_review_reasons: string[];
  needs_exception: string[];
  checks_failed: boolean;
  documents_pending: number;
}

/** A person's note on one thing on the file. */
export interface Noted {
  note: string;
  by: string | null;
  at: string;
}

export interface MemoCondition {
  id: string;
  text: string;
  edited_text: string | null;
  reason: string | null;
  decision: "pending" | "accepted" | "edited" | "rejected";
  priority: string;
  source: "agent" | "user";
  by: string | null;
  met: Noted | null;
}

export interface StaffFile {
  case: CaseRow;
  application: (Terms & { purpose: string | null; submitted_at: string | null; answers: Answers }) | null;
  documents: {
    id: string;
    file_name: string;
    type: string | null;
    status: string;
    supplied_by: string;
    set_aside: boolean;
    set_aside_reason: string | null;
  }[];
  still_needed: { key: string; label: string; provided: boolean }[];
  assessment: Assessment | null;
  /** Differences and "for review" results a person notes before Proceed. */
  points: { key: string; title: string; subject: string; looked_at: Noted | null }[];
  /** Existing debts, listed only when the loan is for paying off debts. */
  debts: { key: string; label: string; monthly_payment: string; balance: string; paid_off: boolean; note: string | null }[];
  /** Staff corrections of what the borrower typed. */
  corrections: { by: string | null; at: string; reason: string; changes: { field: string; before: unknown; after: unknown }[] }[];
  checks: { kind: string; result: string; note: string; amount: string | null; by: string; at: string }[];
  exceptions: {
    id: string;
    rule_id: string;
    reason: string;
    compensating_factors: string;
    status: string;
    raised_by: string;
    mine: boolean;
    reviewed_by: string | null;
    return_reason: string | null;
  }[];
  proposals: (Terms & { status: string; inputs_changed: boolean; sent_by: string; at: string })[];
  request: string | null;
  messages: Letter[];
  report: {
    kind: string;
    version: number;
    status: string;
    current: boolean;
    sections: {
      narrative?: { summary: string; strengths: string[]; points_to_review: string[]; questions: string[] } | null;
      policy_references?: { passage_id: string; source: string; summary: string }[];
      what_if_scenarios?: { label: string; explanation: string; figures: { ref: string; value: string; working: string }[] }[];
    };
    conditions: MemoCondition[];
    agents: { agent: string; status: string }[];
    sign_offs: { by: string; stage: string; outcome: string; note: string | null; at: string }[];
  } | null;
  /** The newest run of the underwriting agent. */
  agents_job: { status: string; stage: string | null; progress: number | null; error: string | null } | null;
  outcomes: { outcome: string; reasons: string; by: string; at: string }[];
  outcome_blockers: Record<string, string[]>;
  loan_match: {
    loan_number: string;
    date_of_birth: string;
    postal_code: string;
    status: string;
    matched_name: string | null;
  } | null;
}

export interface Comparison {
  current: { amount: string; term_months: number; lane: string; figures: Figure[]; rules: RuleResult[] };
  proposed: { amount: string; term_months: number; lane: string; figures: Figure[]; rules: RuleResult[] };
  blockers: string[];
}

export const staffApi = {
  dashboard: () => send<Dashboard>("GET", "/lending/dashboard"),
  cases: (product: "mortgage" | "personal_loan") => send<{ items: CaseRow[] }>("GET", `/lending/cases?product=${product}`),
  file: (id: string) => send<StaffFile>("GET", `/lending/cases/${id}`),
  /** Every action answers with the file as it now is. */
  act: (id: string, action: string, body?: unknown) => {
    const path = `/lending/cases/${id}/${action}`;
    return send<StaffFile>("POST", action === "memo" ? routedPath(path) : path, body); // "memo" starts the agents
  },
  simulate: (id: string, body: { amount: string; term_months: number }) =>
    send<Comparison>("POST", `/lending/cases/${id}/terms/simulate`, body),
  upload: (id: string, file: File) => {
    const body = new FormData();
    body.append("files", file);
    body.append("declared_type", "auto");
    return send<unknown>("POST", `/cases/${id}/documents`, body);
  },
};

// --- chat ---------------------------------------------------------------------------------------

/** What an answer rests on: a case, a rule of the personal loan policy, or a section of the process guide. */
export type ChatCitation =
  | { type: "case"; id: string; case_ref: string }
  | { type: "policy" | "guide"; id: string; title: string; source: string; lines: string[] };

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  citations: ChatCitation[];
  /** A2UI cards the server built from the look-ups behind the answer (see `lib/a2ui.ts`). Checked before they are drawn. */
  surfaces?: unknown[];
  at: string;
}

/** A conversation as the "Earlier" list shows it. */
export interface ChatSummary {
  id: string;
  title: string;
  at: string;
  pinned: boolean;
}

export const chatApi = {
  conversations: () => send<{ items: ChatSummary[] }>("GET", "/chat/conversations"),
  conversation: (id: string) => send<{ id: string; messages: ChatMessage[] }>("GET", `/chat/conversations/${id}`),
  pin: (id: string, pinned: boolean) => send<ChatSummary>("PATCH", `/chat/conversations/${id}`, { pinned }),
  remove: (id: string) => send<{ id: string }>("DELETE", `/chat/conversations/${id}`),
  ask: (question: string, conversationId: string | null) =>
    send<{ conversation_id: string; answer: ChatMessage }>(
      "POST",
      "/chat/messages",
      routedBody({ question, conversation_id: conversationId }),
    ),
};

export const LANE_LABEL: Record<string, string> = {
  information_missing: "Information missing",
  outside_policy: "Outside policy",
  exceptions_to_review: "Exceptions to review",
  no_exceptions_found: "No exceptions found",
};
