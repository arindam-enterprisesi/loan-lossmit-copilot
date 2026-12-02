// Mock credit report analysis for Daniel Reyes. It is written in the shape the REAL backend sends
// (backend/app/api/schemas/credit.py), then read by the same translation the real answer goes through
// (src/lib/credit-real.ts), so demo mode and real mode show the screen the same way.
//
// The figures come from the sample report (credit_report_2026-10-12.pdf, rendered from
// data/synthetic/scenarios/daniel_reyes.json) and Feature Design 4.8: scores 712, 698 and 705, so the
// representative score is 705; Northgate Card utilization 36.75% against the illustrative 30% level;
// total revolving utilization 28.00%; one 30-day late payment 19 months before the report; monthly
// payments of 693.00; a Harbor Retail card opened the day of an inquiry, and an Orion Mortgage inquiry
// with no matching account. The working text is what the backend writes for each figure.
//
// The mock stands in for the backend, which works every figure out in plain code (Feature Design 4.5).
// The screen never calculates.
import type { RealFlag } from "@/lib/assets-real";
import type { RealCalc, RealRef } from "@/lib/calc-real";
import { toCreditAnalysis, type RealCreditAnalysis, type RealTradeline } from "@/lib/credit-real";
import type { CreditAnalysis } from "@/lib/credit-types";
import { DANIEL_CASE_ID } from "./data";

/** Which cases have a credit report to analyse. Only Daniel's for now. */
export const hasCreditSeed = (caseId: string): boolean => caseId === DANIEL_CASE_ID;

/** The credit report's document ID in a sample real answer (tests). The demo's own documents do not include the report. */
export const SAMPLE_CREDIT_DOCUMENT_ID = "11111111-1111-4111-8111-cccccccccccc";

interface Options {
  /** The analysis ID. */
  id?: string;
  /** When the run finished, ISO. */
  at?: string;
  /** The report's document ID. Without one the report lines are shown as text, with no link. */
  documentId?: string | null;
}

const VERSION = "thresholds@2026-11-19.1";

export function realDanielCredit({ id = "c0000000-0000-4000-8000-000000000001", at = "2026-11-26T09:00:00.000Z", documentId = SAMPLE_CREDIT_DOCUMENT_ID }: Options = {}): RealCreditAnalysis {
  const ref = (field: string, lines: string[]): RealRef => ({ document_id: documentId, field, line_ids: lines });

  const calc = (name: string, value: string, unit: string, formula: string, working: string, evidence: RealRef[], inputs: Record<string, string> = {}): RealCalc => ({
    id: `calc-${name}`,
    name,
    value,
    unit,
    formula,
    inputs,
    working,
    config_version: VERSION,
    evidence,
  });

  const flag = (n: number, code: string, severity: string, message: string, working: string | null, refs: RealRef[]): RealFlag => ({
    id: `77777777-7777-4777-8777-${String(n).padStart(12, "0")}`,
    code,
    severity,
    message,
    status: "open",
    working,
    refs,
  });

  const lines = (from: number, to: number): string[] => Array.from({ length: to - from + 1 }, (_, i) => `p1-L${from + i}`);
  // The lines each account was read from. The backend leaves out a remarks line that says "none", so the
  // first two accounts have three lines and the others four (checked against the running backend, 26 Nov).
  const spans: [number, number][] = [[11, 13], [15, 17], [19, 22], [23, 26], [27, 30]];
  const span = (n: number): string[] => lines(...spans[n - 1]);

  type Given = Pick<RealTradeline, "creditor" | "account_type" | "opened_on" | "balance" | "credit_limit" | "monthly_payment" | "remarks" | "line_ids"> &
    Partial<RealTradeline>;
  const line = (n: number, t: Given): RealTradeline => ({
    id: `55555555-5555-4555-8555-${String(n).padStart(12, "0")}`,
    position: n,
    ownership: "individual",
    status: "open",
    past_due: "0.00",
    late_30: 0,
    late_60: 0,
    late_90: 0,
    last_late_on: null,
    utilization: null,
    utilization_over_review_level: false,
    months_since_last_late: null,
    late_in_lookback: false,
    derogatory: false,
    ...t,
  });

  // Utilization and the months since the last late payment, as the backend works them out.
  const northgateUse = calc("utilization_northgate_card", "0.367500", "ratio", "balance / credit limit", "2,940.00 / 8,000.00 = 36.75%", [ref("tradeline_001", span(1))], { balance: "2940.00", credit_limit: "8000.00" });
  const cardinalUse = calc("utilization_cardinal_rewards_visa", "0.206667", "ratio", "balance / credit limit", "1,240.00 / 6,000.00 = 20.67%", [ref("tradeline_002", span(2))], { balance: "1240.00", credit_limit: "6000.00" });
  const harborUse = calc("utilization_harbor_retail_card", "0.150000", "ratio", "balance / credit limit", "300.00 / 2,000.00 = 15.00%", [ref("tradeline_003", span(3))], { balance: "300.00", credit_limit: "2000.00" });
  const northgateLate = calc(
    "months_since_last_late_northgate_card",
    "19",
    "months",
    "whole months from the most recent late payment to the report date",
    "2025-03-05 to 2026-10-12 = 19 months",
    [ref("tradeline_001", span(1))],
    { last_late_on: "2025-03-05", report_date: "2026-10-12" },
  );
  const totalUse = calc(
    "total_revolving_utilization",
    "0.280000",
    "ratio",
    "total revolving balances / total revolving limits",
    "4,480.00 / 16,000.00 = 28.00%",
    [ref("tradeline_001", span(1)), ref("tradeline_002", span(2)), ref("tradeline_003", span(3))],
    { balances: "4480.00", limits: "16000.00" },
  );
  const representative = calc(
    "representative_score",
    "705",
    "score",
    "middle of three scores, the lower of two",
    "Scores 712, 698, 705: the middle of the scores is 705",
    [ref("scores", ["p1-L9"])],
    { "Bureau A": "712", "Bureau B": "698", "Bureau C": "705" },
  );
  // The backend lists one total per account type (in alphabetical order), then the total for every account.
  const installment = calc("monthly_payments_installment", "530.00", "usd", "sum of the monthly payments on installment accounts", "420.00 + 110.00 = 530.00", [ref("tradeline_004", span(4)), ref("tradeline_005", span(5))]);
  const revolving = calc("monthly_payments_revolving", "163.00", "usd", "sum of the monthly payments on revolving accounts", "88.00 + 40.00 + 35.00 = 163.00", [ref("tradeline_001", span(1)), ref("tradeline_002", span(2)), ref("tradeline_003", span(3))]);
  const everyAccount = calc(
    "monthly_payments_total",
    "693.00",
    "usd",
    "sum of the monthly payments on every account",
    "88.00 + 40.00 + 35.00 + 420.00 + 110.00 = 693.00",
    [1, 2, 3, 4, 5].map((n) => ref(`tradeline_${String(n).padStart(3, "0")}`, span(n))),
  );

  const tradelines: RealTradeline[] = [
    line(1, {
      creditor: "Northgate Card",
      account_type: "revolving",
      opened_on: "2019-06-14",
      balance: "2940.00",
      credit_limit: "8000.00",
      monthly_payment: "88.00",
      late_30: 1,
      last_late_on: "2025-03-05",
      remarks: "",
      line_ids: span(1),
      utilization: northgateUse,
      utilization_over_review_level: true,
      months_since_last_late: northgateLate,
      late_in_lookback: true,
    }),
    line(2, {
      creditor: "Cardinal Rewards Visa",
      account_type: "revolving",
      opened_on: "2021-02-02",
      balance: "1240.00",
      credit_limit: "6000.00",
      monthly_payment: "40.00",
      remarks: "",
      line_ids: span(2),
      utilization: cardinalUse,
    }),
    line(3, {
      creditor: "Harbor Retail Card",
      account_type: "revolving",
      opened_on: "2026-09-08",
      balance: "300.00",
      credit_limit: "2000.00",
      monthly_payment: "35.00",
      remarks: "new account",
      line_ids: span(3),
      utilization: harborUse,
    }),
    line(4, {
      creditor: "Lakeshore Auto Finance",
      account_type: "installment",
      opened_on: "2023-04-11",
      balance: "14860.00",
      credit_limit: null,
      monthly_payment: "420.00",
      remarks: "auto loan",
      line_ids: span(4),
    }),
    line(5, {
      creditor: "Brightpath Student Loan Servicing",
      account_type: "installment",
      opened_on: "2017-09-01",
      balance: "18430.00",
      credit_limit: null,
      monthly_payment: "110.00",
      remarks: "student loan",
      line_ids: span(5),
    }),
  ];

  return {
    id,
    case_id: DANIEL_CASE_ID,
    status: "succeeded",
    started_at: at,
    finished_at: at,
    config_versions: { thresholds: { version: "2026-11-19.1", label: "illustrative" } },
    tag: "Sample credit report (simulated). No credit bureau was contacted.",
    note: "Says what the report shows and flags it for a person to look at. It makes no credit decision.",
    alerts: [],
    scores: [
      { bureau: "Bureau A", score: 712, is_representative: false, line_ids: ["p1-L7"] },
      { bureau: "Bureau B", score: 698, is_representative: false, line_ids: ["p1-L8"] },
      { bureau: "Bureau C", score: 705, is_representative: true, line_ids: ["p1-L9"] },
    ],
    representative: { score: 705, bureau: "Bureau C", method: "middle_of_three_lower_of_two", calculation: representative },
    tradelines,
    total_revolving_utilization: totalUse,
    monthly_payments: [installment, revolving, everyAccount],
    inquiries: [
      { id: "66666666-6666-4666-8666-000000000001", position: 1, creditor: "Harbor Retail", inquired_on: "2026-09-08", in_window: true, matched_tradeline_id: tradelines[2].id, matched_account: "Harbor Retail Card", line_ids: ["p1-L32"] },
      { id: "66666666-6666-4666-8666-000000000002", position: 2, creditor: "Orion Mortgage", inquired_on: "2026-07-08", in_window: true, matched_tradeline_id: null, matched_account: null, line_ids: ["p1-L33"] },
    ],
    derogatory: [],
    // In the order the backend lists them (by code), with no working text of their own: the working is on the figures.
    flags: [
      flag(1, "CR-I102", "info", "The Harbor Retail inquiry of 2026-09-08 matches the new account Harbor Retail Card, opened 2026-09-08.", null, [ref("inquiry_001", ["p1-L32"]), ref("tradeline_003", span(3))]),
      flag(2, "CR-W101", "warning", "Northgate Card utilization is 36.75%, above the review level of 30.00%.", null, [ref("tradeline_001", span(1))]),
      flag(3, "CR-W102", "warning", "A 30-day late payment on Northgate Card, 19 months before the report date (lookback 24 months).", null, [ref("tradeline_001", span(1))]),
      flag(4, "CR-W103", "warning", "The Orion Mortgage inquiry of 2026-07-08 has no account opened within 30 days of it.", null, [ref("inquiry_002", ["p1-L33"])]),
    ],
    summary: [
      "One 30-day late payment on Northgate Card, 19 months before the report date.",
      "Northgate Card utilization is 36.75%, above the review level.",
      "The Harbor Retail inquiry matches the new account Harbor Retail Card.",
      "The Orion Mortgage inquiry has no matching account.",
    ],
    calculations: [representative, northgateUse, cardinalUse, harborUse, northgateLate, totalUse, installment, revolving, everyAccount],
  };
}

/** What the demo shows after a run: the real-shaped answer above, with no document link (the demo's documents have no credit report). */
export function buildDanielCredit(at: string, id: string, caseId: string = DANIEL_CASE_ID): CreditAnalysis {
  return toCreditAnalysis(realDanielCredit({ at, id, documentId: null }), caseId);
}
