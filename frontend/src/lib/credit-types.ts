// Types for the Credit report screen (Feature Design section 4).
//
// These are the shapes the screen uses. The real backend answer (backend/app/api/schemas/credit.py, on
// `main`) has its own shape, which credit-real.ts translates into these, so the screen sees one shape in
// demo and real mode. The credit endpoints are in contracts/openapi.yaml since PR #23 (CreditAnalysisOut);
// credit-real.ts is written from that and from the backend's own schema.
//
// Every figure is text exactly as the backend calculated it ("705", "36.75", "2940.00"), never a number,
// and carries its working and evidence (CLAUDE.md rules 1 and 2). The report is simulated and nothing here
// decides anything: it says what the report shows (rule 3).
import type { WorkingStep } from "@/components/shared/show-working-drawer";
import type { AssetFlag } from "./assets-types";
import type { EvidenceLink } from "./income-types";

/** How a figure is written: an amount, a percentage (no % sign in the value), a score, or a count of months. */
export type CreditUnit = "money" | "percent" | "score" | "months";

/** One calculated figure with the steps that produced it. */
export interface CreditFigure {
  value: string;
  unit: CreditUnit;
  working: WorkingStep[];
  evidence: EvidenceLink[];
}

export interface CreditScore {
  /** As the report names it, e.g. "Bureau A". */
  bureau: string;
  score: number;
  /** The score the method chose. */
  is_representative: boolean;
  line_ids: string[];
}

export interface RepresentativeScore {
  score: number;
  bureau: string | null;
  /** The method's setting name, e.g. "middle_of_three_lower_of_two". */
  method: string;
  figure: CreditFigure;
}

export interface CreditTradeline {
  id: string;
  creditor: string;
  /** "revolving", "installment" and so on, as the report says. */
  account_type: string;
  ownership: string | null;
  /** ISO date. */
  opened_on: string | null;
  status: string | null;
  balance: string | null;
  credit_limit: string | null;
  monthly_payment: string | null;
  past_due: string | null;
  late_30: number;
  late_60: number;
  late_90: number;
  /** ISO date. */
  last_late_on: string | null;
  remarks: string;
  /** The report lines this account was read from, e.g. "p1-L11". */
  line_ids: string[];
  /** Revolving accounts only. */
  utilization: CreditFigure | null;
  utilization_over_review_level: boolean;
  months_since_last_late: CreditFigure | null;
  late_in_lookback: boolean;
  derogatory: boolean;
}

export interface CreditInquiry {
  id: string;
  creditor: string;
  /** ISO date. */
  inquired_on: string | null;
  /** Within the inquiry window that is checked. */
  in_window: boolean;
  /** The new account opened near the inquiry, or null for "no new account found". */
  matched_account: string | null;
  line_ids: string[];
}

/** A monthly payment total: one account type, or every account. */
export interface CreditPayment {
  id: string;
  label: string;
  figure: CreditFigure;
}

export interface CreditAnalysis {
  id: string;
  case_id: string;
  run_at: string;
  settings_label: "illustrative" | "authoritative";
  /** "Sample credit report (simulated). No credit bureau was contacted." */
  tag: string;
  /** "Says what the report shows and flags it for a person to look at. It makes no credit decision." */
  note: string;
  /** The credit report document the lines belong to, when the backend says which, so a line can be opened. */
  document_id: string | null;
  /** Fraud alerts, freezes and consumer statements. Always shown first. */
  alerts: AssetFlag[];
  scores: CreditScore[];
  representative: RepresentativeScore | null;
  tradelines: CreditTradeline[];
  total_revolving_utilization: CreditFigure | null;
  payments: CreditPayment[];
  inquiries: CreditInquiry[];
  derogatory: CreditTradeline[];
  flags: AssetFlag[];
  /** The template summary: one sentence each, filled from the results. */
  summary: string[];
}
