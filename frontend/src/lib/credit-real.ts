// Reads the real backend's credit report answer into the shape the Credit report screen uses. The real
// shape is in backend/app/api/schemas/credit.py (CreditAnalysisOut, on `main`; in contracts/openapi.yaml
// since PR #23). This file only translates: it renames fields, picks display units, and cuts the backend's
// working text into steps. It never calculates (CLAUDE.md rule 1). A ratio is shown as the percentage the
// backend wrote at the end of its own working ("... = 36.75%"), because it sends ratios as six-place
// decimals ("0.367500").
//
// If the backend's shape changes, this is the only file that changes.
import { flagOf, settingsLabel, type RealFlag } from "./assets-real";
import { evidenceOf, shownValue, stepOf, type RealCalc, type RealRef } from "./calc-real";
import { paymentLabel } from "./credit";
import type {
  CreditAnalysis,
  CreditFigure,
  CreditInquiry,
  CreditScore,
  CreditTradeline,
  CreditUnit,
  RepresentativeScore,
} from "./credit-types";

// --- what the backend sends ----------------------------------------------------------------

export interface RealScore {
  bureau: string;
  score: number;
  is_representative: boolean;
  line_ids: string[];
}

export interface RealTradeline {
  id: string;
  position: number;
  creditor: string;
  account_type: string;
  ownership: string | null;
  opened_on: string | null;
  status: string | null;
  balance: string | null;
  credit_limit: string | null;
  monthly_payment: string | null;
  past_due: string | null;
  late_30: number;
  late_60: number;
  late_90: number;
  last_late_on: string | null;
  remarks: string;
  line_ids: string[];
  /** Revolving accounts only: balance over limit. */
  utilization: RealCalc | null;
  utilization_over_review_level: boolean;
  months_since_last_late: RealCalc | null;
  late_in_lookback: boolean;
  derogatory: boolean;
}

export interface RealInquiry {
  id: string;
  position: number;
  creditor: string;
  inquired_on: string | null;
  in_window: boolean;
  matched_tradeline_id: string | null;
  /** "No new account found" is a null match. */
  matched_account: string | null;
  line_ids: string[];
}

export interface RealRepresentative {
  score: number;
  bureau: string | null;
  method: string;
  calculation: RealCalc;
}

export interface RealCreditAnalysis {
  id: string;
  case_id: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  config_versions: Record<string, unknown>;
  tag: string;
  note: string;
  alerts: RealFlag[];
  scores: RealScore[];
  representative: RealRepresentative | null;
  tradelines: RealTradeline[];
  total_revolving_utilization: RealCalc | null;
  /** One total per account type, then the total for every account. */
  monthly_payments: RealCalc[];
  inquiries: RealInquiry[];
  derogatory: RealTradeline[];
  flags: RealFlag[];
  summary: string[];
  /** Every figure, with its working (the ones above are picked out of it). */
  calculations: RealCalc[];
}

// --- figures ---------------------------------------------------------------------------------

/** What the backend's unit means for display. A ratio is written as the backend's own percentage. */
function unitOf(calc: RealCalc, shownUnit: "money" | "percent"): CreditUnit {
  if (calc.unit === "score") return "score";
  if (calc.unit === "months") return "months";
  return shownUnit;
}

function figureOf(calc: RealCalc | null): CreditFigure | null {
  if (!calc) return null;
  const shown = shownValue(calc);
  return { value: shown.value, unit: unitOf(calc, shown.unit), working: [stepOf(calc)], evidence: evidenceOf(calc.evidence) };
}

// --- scores, accounts and inquiries --------------------------------------------------------------

const scoreOf = (s: RealScore): CreditScore => ({
  bureau: s.bureau,
  score: s.score,
  is_representative: s.is_representative,
  line_ids: s.line_ids,
});

const tradelineOf = (t: RealTradeline): CreditTradeline => ({
  id: t.id,
  creditor: t.creditor,
  account_type: t.account_type,
  ownership: t.ownership,
  opened_on: t.opened_on,
  status: t.status,
  balance: t.balance,
  credit_limit: t.credit_limit,
  monthly_payment: t.monthly_payment,
  past_due: t.past_due,
  late_30: t.late_30,
  late_60: t.late_60,
  late_90: t.late_90,
  last_late_on: t.last_late_on,
  remarks: t.remarks,
  line_ids: t.line_ids,
  utilization: figureOf(t.utilization),
  utilization_over_review_level: t.utilization_over_review_level,
  months_since_last_late: figureOf(t.months_since_last_late),
  late_in_lookback: t.late_in_lookback,
  derogatory: t.derogatory,
});

const inquiryOf = (i: RealInquiry): CreditInquiry => ({
  id: i.id,
  creditor: i.creditor,
  inquired_on: i.inquired_on,
  in_window: i.in_window,
  matched_account: i.matched_account,
  line_ids: i.line_ids,
});

/**
 * The representative score's working. The backend writes it as a sentence with no "= result" ("Scores 712,
 * 698, 705: the middle of the scores is 705"), so the drawer would read "... is 705 = 705". Its own inputs
 * (each bureau's score) make a clearer step: the scores, then the result, with the backend's sentence kept
 * as the note. With no inputs, the usual step is used.
 */
function representativeOf(r: RealRepresentative | null): RepresentativeScore | null {
  const figure = r ? figureOf(r.calculation) : null;
  if (!r || !figure) return null;
  const scores = Object.entries(r.calculation.inputs).map(([bureau, score]) => `${bureau} ${score}`);
  if (scores.length > 0) {
    const sentence = r.calculation.formula.charAt(0).toUpperCase() + r.calculation.formula.slice(1);
    figure.working = [{ label: sentence, formula: scores.join(", "), result: r.calculation.value, note: r.calculation.working }];
  }
  return { score: r.score, bureau: r.bureau, method: r.method, figure };
}

/**
 * The credit report document the lines belong to. The backend names it on each figure's evidence, not on
 * the answer, so it is taken from the first reference that has one. Null if none does.
 */
function documentIdOf(real: RealCreditAnalysis): string | null {
  const refs: RealRef[] = [
    ...(real.representative?.calculation.evidence ?? []),
    ...real.calculations.flatMap((c) => c.evidence),
    ...real.flags.flatMap((f) => f.refs),
    ...real.alerts.flatMap((f) => f.refs),
  ];
  return refs.find((r) => r.document_id)?.document_id ?? null;
}

// --- the whole analysis ----------------------------------------------------------------------

export function toCreditAnalysis(real: RealCreditAnalysis, caseId: string): CreditAnalysis {
  return {
    id: real.id,
    case_id: caseId,
    run_at: real.finished_at ?? real.started_at,
    settings_label: settingsLabel(real.config_versions),
    tag: real.tag,
    note: real.note,
    document_id: documentIdOf(real),
    alerts: real.alerts.map(flagOf),
    scores: real.scores.map(scoreOf),
    representative: representativeOf(real.representative),
    tradelines: real.tradelines.map(tradelineOf),
    total_revolving_utilization: figureOf(real.total_revolving_utilization),
    payments: real.monthly_payments.flatMap((c) => {
      const figure = figureOf(c);
      return figure ? [{ id: c.name, label: paymentLabel(c.name), figure }] : [];
    }),
    inquiries: real.inquiries.map(inquiryOf),
    derogatory: real.derogatory.map(tradelineOf),
    flags: real.flags.map(flagOf),
    summary: real.summary,
  };
}
