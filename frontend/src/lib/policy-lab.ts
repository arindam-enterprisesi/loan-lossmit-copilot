// The policy lab. Every figure arrives already formatted by the server; nothing is calculated here.
import { routedBody } from "./model-routing";
import { sessionEnded } from "./api";
import { ApiError } from "./api-error";

const BASE = "/api/proxy/lending/policy-lab";

async function call(method: string, path: string, body?: unknown): Promise<Response> {
  const form = typeof FormData !== "undefined" && body instanceof FormData;
  const res = await fetch(`${BASE}${path}`, {
    method,
    cache: "no-store",
    headers: body === undefined || form ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : form ? (body as FormData) : JSON.stringify(body),
  });
  if (!res.ok) {
    if (res.status === 401) sessionEnded.redirect();
    const problem = (await res.json().catch(() => ({}))) as { message?: string; code?: string };
    throw new ApiError(res.status, problem.message ?? `The server answered ${res.status}.`, problem.code);
  }
  return res;
}

const send = async <T>(method: string, path: string, body?: unknown) => (await (await call(method, path, body)).json()) as T;

export interface Change {
  parameter_id: string;
  value: string;
}

export interface DescribedChange {
  parameter_id: string;
  name: string;
  from: string;
  to: string;
  from_shown: string;
  to_shown: string;
  class: string;
  regional: boolean;
  reprices: boolean;
  direction?: "looser" | "tighter";
}

export interface Parameter {
  id: string;
  key: string;
  value: string | null;
  shown: string;
  unit: string;
  source: string;
  meaning: string;
  class: string;
  changeable: boolean;
  regional: boolean;
  reprices: boolean;
  used: boolean;
  rule_id: string | null;
  lab_limits?: { min: string; max: string } | null;
}

export interface Passage {
  ref: string;
  source: string;
  heading: string;
  lines: string[];
}

export interface Policy {
  version: string;
  label: string;
  parameters: Parameter[];
  rules: { rule_id: string; title: string; passages: Passage[] }[];
  fixed_controls: { id: string; title: string }[];
  history: { version: string; first_seen: string; current: boolean; changes: { parameter_id: string; from: string | null; to: string | null }[] }[];
  consistency: { text: string }[];
}

export interface Dataset {
  id: string;
  name: string;
  source: "synthetic" | "imported";
  status: "ready" | "blocked";
  row_count: number;
  excluded_count: number;
  at: string;
  note: string | null;
  quality?: {
    loans: number;
    loans_with_history: number;
    bad_loans: number;
    from: string | null;
    to: string | null;
    outcomes: Record<string, number>;
    issues: { line: number; reference: string; level: string; message: string }[];
    issue_count: number;
  };
}

export interface Metric {
  value: string | null;
  shown: string;
  working: string;
}

export interface Guard {
  id: string;
  title: string;
  state: "within" | "broken" | "not_enough_evidence" | "existing_breach";
  shown: string;
  effect?: "block" | "warn";
  note?: string | null;
}

/** A guard in one of these states does not count against a change. */
export const passes = (state: string) => state === "within" || state === "existing_breach";

export interface PeriodFigures {
  applications: number;
  within_rate: string;
  newly_within: number;
  estimated_bad_rate: string;
  guards_not_passed: string[];
}

export interface Periods {
  cut: string;
  earlier: PeriodFigures;
  later: PeriodFigures;
  differs: string[];
}

export interface Summary {
  applications: number;
  groups: Record<string, number>;
  within_rate: Metric;
  lending_volume: Metric;
  risk: { observed_bad_rate: Metric; estimated_bad_rate: Metric; observed_interval: string[] | null };
  guards: Guard[];
  different_terms_count?: Metric;
}

export interface Candidate {
  id: string;
  changes: DescribedChange[];
  passes: boolean;
  newly_within: number;
  no_longer_within: number;
  repriced: number;
  within_rate_shown: string;
  estimated_bad_rate_shown: string;
  guards: { id: string; title: string; state: string }[];
  regional: boolean;
  not_accepted_before: boolean;
  later?: (PeriodFigures & { passes: boolean; differs: string[] }) | null;
}

export interface SuggestionRun {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  error: string | null;
  output: {
    search: {
      tried: number;
      candidates: Candidate[];
      today: { within_rate_shown: string; estimated_bad_rate_shown: string };
      periods?: { cut: string; searched: number; checked: number } | null;
    };
    advice?: { suggestions: { candidate_id: string; why: string; check_first: string[]; finding_ids: string[] }[]; note: string };
    advice_unavailable?: string;
  } | null;
}

export interface Analysis {
  champion: Summary;
  champion_version: string;
  findings: { id: string; kind: string; text: string; count: number; of: number }[];
  consistency: { text: string }[];
  latest_suggestions: SuggestionRun | null;
}

export interface MetricRow {
  id: string;
  label: string;
  today: string;
  proposed: string;
  working: string;
}

export interface RuleRow {
  rule_id: string;
  title: string;
  today: number;
  proposed: number;
}

export interface Movement {
  table: { from: string; to: string; count: number }[];
  newly_within: number;
  no_longer_within: number;
  changed: number;
  repriced: number;
}

export interface Segments {
  [name: string]: { label: string; within_rate: Metric }[];
}

export interface Backtest {
  id: string;
  dataset: Dataset;
  at: string;
  out_of_date: boolean;
  note: string;
  champion: Summary & { segments: Segments };
  scenarios: {
    name: string;
    changes: DescribedChange[];
    metrics: MetricRow[];
    rules: RuleRow[];
    result: Summary & { movement: Movement; segments: Segments; periods?: Periods | null };
  }[];
}

export interface BacktestListItem {
  id: string;
  dataset_name: string;
  at: string;
  out_of_date: boolean;
  scenarios: string[];
}

export interface ApplicationRow {
  row_id: string;
  reference: string;
  application_date: string;
  amount: string;
  term_months: number;
  today: string;
  proposed: string;
  recorded_outcome: string | null;
}

export interface Side {
  group: string;
  grade: string;
  results: { rule_id: string; title: string; status: string; detail: string; clause: string }[];
  figures: { name: string; shown: string; working: string }[];
}

export interface ApplicationDetail {
  reference: string;
  gates: { id: string; title: string }[];
  recorded_outcome: string | null;
  application?: { amount: string; term_months: number };
  booked_terms?: { amount: string | null; term_months: number | null; differs: boolean } | null;
  repayment: { booked: boolean; months_on_book: number | null; worst_days_past_due_12m: number | null };
  today: Side;
  proposed: Side;
}

export interface ProposalSummary {
  id: string;
  code: string;
  title: string;
  state: "draft" | "submitted" | "accepted" | "not_accepted" | "returned";
  origin: string;
  at: string;
  author: string;
  reviewer: string | null;
  review_note: string | null;
  out_of_date: boolean;
}

export interface Report {
  version: number;
  at: string;
  by: string;
  content: {
    dataset: Dataset;
    changes: DescribedChange[];
    metrics: MetricRow[];
    rules: RuleRow[];
    movement: Movement;
    guards: (Guard & { words: string })[];
    limitations: string[];
    periods?: Periods | null;
  };
  narrative: {
    status: "not_requested" | "queued" | "ready" | "not_available";
    reason?: string;
    summary?: string;
    benefits?: { text: string; metric_ids: string[] }[];
    risks?: { text: string; metric_ids: string[] }[];
  };
}

export interface GuardReview {
  blocking: { id: string; title: string; words: string }[];
  to_acknowledge: { id: string; title: string; words: string }[];
  needs_evidence: boolean;
}

export interface Proposal extends ProposalSummary {
  changes: DescribedChange[];
  rationale: string;
  reports: Report[];
  report_is_current: boolean;
  guard_review?: GuardReview;
  may_review: boolean;
  history: { at: string; action: string; by: string; reason: string | null }[];
}

export interface PolicyDocumentSummary {
  id: string;
  file_name: string;
  status: "queued" | "running" | "done" | "failed";
  error: string | null;
  at: string;
}

export interface ExtractedRule {
  id: string;
  quote: string;
  lines: string[];
  parameter_key: string | null;
  parameter_id: string | null;
  value: string | null;
  today: string | null;
  status: "matches" | "differs" | "conflicting" | "unclear" | "not_executable";
  flags: string[];
  locked: boolean;
  condition: string | null;
  exception: string | null;
  reviews: { action: string; value: string | null; note: string; by: string; at: string }[];
  current: { state: "to_review" | "confirmed" | "rejected"; value: string | null; class: string };
}

export interface PolicyDocument extends PolicyDocumentSummary {
  rules: ExtractedRule[];
  missing: { key: string; parameter_id: string }[];
  lines: { id: string; text: string }[];
}

export interface Citation {
  type: "policy" | "finding" | "challenger";
  id?: string;
  title?: string;
  lines?: string[];
  changes?: Change[];
}

export interface ChatReply {
  answer: string;
  citations: Citation[];
  looked_up: string[];
}

export const policyLab = {
  policy: () => send<Policy>("GET", "/policy"),
  datasets: () => send<{ items: Dataset[] }>("GET", "/datasets"),
  dataset: (id: string) => send<Dataset>("GET", `/datasets/${id}`),
  createSynthetic: () => send<Dataset>("POST", "/datasets/synthetic"),
  importDataset: (file: File) => {
    const form = new FormData();
    form.set("file", file);
    return send<Dataset>("POST", "/datasets", form);
  },
  template: async () => (await call("GET", "/datasets/template")).text(),
  analysis: (id: string) => send<Analysis>("GET", `/datasets/${id}/analysis`),
  suggest: (id: string) => send<SuggestionRun>("POST", `/datasets/${id}/suggestions`),
  suggestions: (runId: string) => send<SuggestionRun>("GET", `/suggestions/${runId}`),
  backtests: () => send<{ items: BacktestListItem[] }>("GET", "/backtests"),
  backtest: (id: string) => send<Backtest>("GET", `/backtests/${id}`),
  runBacktest: (dataset_id: string, scenarios: { name: string; changes: Change[] }[]) =>
    send<Backtest>("POST", "/backtests", { dataset_id, scenarios }),
  applications: (id: string, scenario: number, show: string) =>
    send<{ total: number; items: ApplicationRow[] }>("GET", `/backtests/${id}/applications?scenario=${scenario}&show=${show}&limit=100`),
  application: (id: string, rowId: string, scenario: number) =>
    send<ApplicationDetail>("GET", `/backtests/${id}/applications/${rowId}?scenario=${scenario}`),
  proposals: () => send<{ items: ProposalSummary[] }>("GET", "/proposals"),
  proposal: (id: string) => send<Proposal>("GET", `/proposals/${id}`),
  createProposal: (body: { title: string; changes: Change[]; rationale?: string; origin?: string; revises?: string }) =>
    send<Proposal>("POST", "/proposals", body),
  report: (id: string, backtest_id: string) => send<Proposal>("POST", `/proposals/${id}/report`, { backtest_id }),
  submit: (id: string) => send<Proposal>("POST", `/proposals/${id}/submit`),
  review: (id: string, action: "accept" | "do_not_accept" | "return", note: string, acknowledged: string[] = []) =>
    send<Proposal>("POST", `/proposals/${id}/review`, { action, note, acknowledged }),
  exportChange: (id: string) => send<{ files: Record<string, string>; diff: string; notes: string[] }>("GET", `/proposals/${id}/export`),
  documents: () => send<{ items: PolicyDocumentSummary[] }>("GET", "/documents"),
  document: (id: string) => send<PolicyDocument>("GET", `/documents/${id}`),
  uploadDocument: (file: File) => {
    const form = new FormData();
    form.set("file", file);
    return send<PolicyDocument>("POST", "/documents", form);
  },
  reviewRule: (id: string, ruleId: string, body: { action: string; value?: string; note?: string }) =>
    send<PolicyDocument>("POST", `/documents/${id}/rules/${ruleId}/review`, body),
  documentChallenger: (id: string) => send<{ proposal: Proposal; locked: string[] }>("POST", `/documents/${id}/challenger`),
  ask: (body: { question: string; dataset_id: string; backtest_id?: string | null; earlier: { role: string; content: string }[] }) =>
    send<ChatReply>("POST", "/chat", routedBody(body)),
};

/** Result groups, in the order they are shown. */
export const GROUPS: [string, string][] = [
  ["clear", "No exceptions found"],
  ["review", "For review"],
  ["exception", "Needs an exception"],
  ["outside", "Outside policy"],
  ["cannot_check", "Cannot check"],
];
export const groupLabel = (code: string) => GROUPS.find(([g]) => g === code)?.[1] ?? code;
