// Types for the two agent screens: the Underwriting copilot (Feature Design 6) and the Loss Mitigation
// recommendation (Feature Design 8).
//
// The read and review side of both is on `main` (backend/app/api/routers/underwriting.py and
// lm_recommendation.py, shapes in backend/app/api/schemas/reports.py), but not in contracts/openapi.yaml.
// Starting a run and re-running one agent are Arindam's and are not on `main` yet. These types follow the
// backend's own shapes where they exist (see copilot-real.ts for the translation), and are my proposal for
// the rest. Only the mock changes a status or works out a figure: the screens show what they are given.
//
// Nothing here decides anything. A report is a draft until a person reviews it, and a sign-off records
// that a review happened: it is never a decision (CLAUDE.md rule 3).

/** Review order for findings and conditions. It says what to look at first and nothing about the loan. */
export type Priority = "significant" | "attention" | "information";

export type AgentName = "researcher" | "writer" | "critic";

/** The backend's "queued" is shown as waiting and its "succeeded" as done. */
export type AgentStatus = "waiting" | "running" | "done" | "failed";

export interface AgentRun {
  agent: AgentName;
  /** 1 for the first try; goes up each time the agent is re-run. */
  attempt: number;
  status: AgentStatus;
  /** One line on what the agent did. The backend does not promise it. */
  summary: string | null;
  /** Why it failed, when it did. */
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

/** What a finding, a conflict or a condition came from. `id` is the calculation name, rule ID, checklist item, document or passage. */
export type EvidenceKind = "calculation" | "rule" | "checklist" | "document" | "passage";

export interface EvidenceRef {
  kind: EvidenceKind;
  id: string;
  /** For a document reference: the lines it came from. */
  line_ids?: string[];
}

export interface Finding {
  id: string;
  priority: Priority;
  title: string;
  detail: string;
  evidence: EvidenceRef[];
}

/** Two findings that point different ways, shown openly. `figures` are the values to set side by side, when the sender gives them. */
export interface Conflict {
  title: string;
  detail: string;
  evidence: EvidenceRef[];
  figures?: { label: string; value: string }[];
}

export type ConditionDecision = "pending" | "accepted" | "edited" | "rejected";

export interface Condition {
  id: string;
  position: number;
  /** What the agents (or the reviewer, for their own) wrote. Never changed. */
  text: string;
  priority: Priority;
  source: "agent" | "user";
  decision: ConditionDecision;
  /** The reviewer's version, kept beside the original. */
  edited_text: string | null;
  /** The text to show: the reviewer's edit when there is one. */
  current_text: string;
  reason: string | null;
  decided_by: string | null;
  decided_at: string | null;
}

/** What a reviewer sends for a condition. An edit needs the new text and a reason; a rejection needs a reason. */
export interface ConditionDecisionRequest {
  decision: "accepted" | "edited" | "rejected";
  edited_text?: string;
  reason?: string;
}

export interface ConditionAddRequest {
  text: string;
  priority: Priority;
}

export type ReportStatus = "draft" | "in_review" | "signed_off";

export interface SignOff {
  id: string;
  report_version: number;
  /** A user ID from the real backend (it sends no name yet); "demo.reviewer" in the mock. */
  signed_by: string;
  role: string;
  signed_at: string;
  note: string | null;
  /** Always "Records a review. Not a decision." */
  statement: string;
  /** False when this was a review of a report that is now out of date. Left out means current. */
  current?: boolean;
}

export interface SignOffResult {
  sign_off: SignOff;
  report_status: ReportStatus;
  /** Conditions still undecided when the review was recorded (underwriting only). */
  pending_conditions: number;
}

/** A guideline statement the report relies on, with the passage that supports it. */
export interface GuidelineReference {
  passage_id: string;
  summary: string;
}

export interface SnapshotItem {
  key: string;
  value: string;
}

/** The underwriting report's sections. */
export interface UnderwritingSections {
  snapshot: SnapshotItem[];
  conflicts: Conflict[];
  missing_information: string[];
  potential_risks: string[];
  guideline_references: GuidelineReference[];
  note: string | null;
}

/** One option as the report keeps it. Code writes the option and its status; the reason is the Writer's. */
export interface ReportOption {
  option: WaterfallOptionKey;
  /** The status that counted when the report was written. */
  status: WaterfallStatus;
  /** "not available" when there is none, for example because the final checks removed it. */
  reason: string;
  passage_ids: string[];
}

/** A what-if scenario: a change that was tried to see what would differ. It is not a stored result and changes nothing. */
export interface ReportScenario {
  label: string;
  /** What was changed, e.g. "budget" or "hardship_duration". */
  change: string | null;
  explanation: string;
  figures: { ref: string; value: string; working: string }[];
}

/** The loss mitigation report's sections, in the order the screen shows them. */
export interface LmSections {
  lender_view: string;
  borrower_situation: string;
  /** In the investor's order, never ranked. Empty on a report written before this section existed. */
  options: ReportOption[];
  scenarios: ReportScenario[];
  facts_to_check: string[];
  guideline_references: GuidelineReference[];
  missing_information: string[];
  compliance_points: string[];
  items_for_human_review: string[];
  note: string | null;
}

export interface ReportInfo<S> {
  id: string;
  version: number;
  status: ReportStatus;
  /** "seeded_sample" when it was written by hand for the demo and not by the agents. */
  source: "agents" | "seeded_sample";
  notice: string | null;
  created_at: string;
  sections: S;
  /** True when the Critic did not run, so the report was not checked. The section says "not available". */
  critic_missing: boolean;
}

/** Where a run stands. The report is null until the agents have finished. */
export type RunStatus = "running" | "succeeded" | "failed";

export interface UnderwritingReport {
  run_id: string;
  run_status: RunStatus;
  report: ReportInfo<UnderwritingSections> | null;
  findings: Finding[];
  conditions: Condition[];
  agent_runs: AgentRun[];
  sign_offs: SignOff[];
}

// ---- Loss mitigation: the waterfall and the lender view ---------------------------------------------

export type WaterfallOptionKey =
  | "repayment_plan"
  | "forbearance"
  | "payment_deferral"
  | "loan_modification"
  | "short_sale"
  | "deed_in_lieu";

/** What the rules found for a condition or an option. `met` says its conditions are met and nothing more. */
export type WaterfallStatus = "met" | "not_met" | "not_evaluable" | "not_reached" | "needs_confirmation";

/** The statuses a person may set when overriding a condition. */
export type OverrideStatus = Exclude<WaterfallStatus, "not_reached">;

export interface ConditionOverride {
  status: OverrideStatus;
  reason: string;
  by: string;
  at: string;
}

export interface WaterfallCondition {
  id: string;
  label: string;
  /** The rule as written, e.g. "surplus >= arrears / 6". */
  expression: string;
  /** The values the rule used, as the backend wrote them. */
  values: Record<string, string>;
  /** The passage of the investor guide this rule comes from. */
  passage_id: string | null;
  /** Set by the waterfall from the options before it, never by a person. */
  derived: boolean;
  /** What the rules found. */
  status: WaterfallStatus;
  /** What counts now: the override when there is one. */
  effective_status: WaterfallStatus;
  override: ConditionOverride | null;
}

export interface WaterfallOption {
  option: WaterfallOptionKey;
  order_no: number;
  /** After overrides. */
  status: WaterfallStatus;
  /** What the rules found. */
  original_status: WaterfallStatus;
  conditions: WaterfallCondition[];
  overridden: boolean;
}

export interface LenderFigure {
  name: string;
  value: string;
  unit: string;
  formula: string;
  /** One line ending in "= result". */
  working: string;
}

export interface LenderView {
  foreclosure_loss: string;
  modification_cost: string;
  advantage: string;
  /** The illustrative settings the figures use. */
  settings: Record<string, string | number>;
  figures: LenderFigure[];
  /** "Final terms are never computed here: to be calculated under the investor's own method." */
  final_terms: string;
}

export interface RuleSet {
  name: string;
  version: string;
  label: "illustrative" | "authoritative";
  /** "Illustrative: not an actual investor's requirements." when illustrative. */
  banner: string | null;
}

/** The parts of the recommendation a reviewer can leave a note on. */
export type AnnotationSection =
  | "waterfall"
  | "lender_view"
  | "borrower_situation"
  | "options"
  | "missing_information"
  | "compliance_points"
  | "items_for_human_review";

/** Everything that writes to an agent run log. Only the three in `AgentName` can be re-run. */
export type RunLogAgent =
  | AgentName
  | "supervisor"
  | "guideline_researcher"
  | "regulation_researcher"
  | "whatif_analyst"
  | "communications_drafter";

/** One tool call an agent made: IDs and parameters only, never document text. */
export interface RunLogCall {
  tool: string;
  /** The option or topic the agent was working on, when there is one. */
  scope: string | null;
  summary: string | null;
  evidence_refs: string[];
  error: string | null;
}

/** What one agent did in this run, over every task and attempt. */
export interface RunLogEntry {
  agent: RunLogAgent;
  runs: number;
  /** How many of those runs did not finish, so their part is not available. */
  failed: number;
  /** The written procedures the agent was given, as name@version. */
  skills: string[];
  tool_calls: RunLogCall[];
}

/** Something the final checks took out before the report was saved. The removed text is not kept on screen. */
export interface Removal {
  /** Where it was, as the backend names it, e.g. "option_reasons[0]". */
  part: string;
  reason: string;
}

/** A reviewer's note on one part of the recommendation. Notes are only added: the report text is never changed. */
export interface Annotation {
  id: string;
  section: AnnotationSection;
  text: string;
  /** A user ID from the real backend (no name yet); "demo.reviewer" in the mock. */
  by: string;
  at: string;
}

export interface AnnotationRequest {
  section: AnnotationSection;
  text: string;
}

export type ReviewState = "not_reviewed" | "reviewed" | "awaiting_second" | "returned";

/** A first or second reviewer's record: a review, or a return with its reason. */
export interface ReviewRecord {
  stage: "first" | "second";
  outcome: "reviewed" | "returned";
  by: string;
  at: string;
  note: string | null;
  /** False when it is about an earlier report version or waterfall. */
  current: boolean;
}

/** Where the review of the recommendation stands. A record of reviews, not a decision. */
export interface Review {
  state: ReviewState;
  second_required: boolean;
  reasons: string[];
  /** Oldest first. */
  records: ReviewRecord[];
}

export interface LmRecommendation {
  run_id: string;
  run_status: RunStatus;
  source: "rules_engine" | "seeded_sample";
  notice: string | null;
  rule_set: RuleSet | null;
  waterfall: WaterfallOption[];
  lender_view: LenderView | null;
  /** Null until the agents have written one. */
  report: ReportInfo<LmSections> | null;
  /** Something the report rests on changed after it was written; it may belong to an earlier run. */
  report_out_of_date: boolean;
  /** The reviewer's notes, oldest first. */
  annotations: Annotation[];
  removals: Removal[];
  run_log: RunLogEntry[];
  agent_runs: AgentRun[];
  sign_offs: SignOff[];
  review: Review;
}

export interface OverrideRequest {
  status: OverrideStatus;
  reason: string;
}
