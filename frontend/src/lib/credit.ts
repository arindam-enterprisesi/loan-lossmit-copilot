// Small display helpers for the Credit report screen (Feature Design section 4). Nothing here decides or
// calculates anything: it only chooses words and writes the backend's own figures for a person to read.
import { formatMoney, humanize } from "./format";
import type { CreditFigure, CreditTradeline } from "./credit-types";

export const ACCOUNT_TYPE_LABEL: Record<string, string> = {
  revolving: "Revolving",
  installment: "Installment",
  mortgage: "Mortgage",
  open: "Open",
  other: "Other",
};

export const accountTypeLabel = (type: string): string => ACCOUNT_TYPE_LABEL[type] ?? humanize(type);

/** "705.00" or "19" -> "705" or "19". The backend sends whole numbers as text, sometimes with empty decimals. */
const whole = (value: string): string => value.replace(/\.0+$/, "");

/** The figure as a person reads it: "705", "36.75%", "2,940.00", "19 months". A missing figure is a dash. */
export function creditFigureText(figure: CreditFigure | null | undefined): string {
  if (!figure) return "—";
  switch (figure.unit) {
    case "percent":
      return `${formatMoney(figure.value)}%`;
    case "score":
      return whole(figure.value);
    case "months": {
      const n = whole(figure.value);
      return `${n} ${n === "1" ? "month" : "months"}`;
    }
    default:
      return formatMoney(figure.value);
  }
}

/**
 * How full a utilization bar is, 0 to 100. It reads the percentage the backend already worked out and kept
 * in the figure. It is a picture of that figure, not a calculation of a new one.
 */
export function barWidth(figure: CreditFigure | null | undefined): number {
  if (!figure || figure.unit !== "percent") return 0;
  const n = Number.parseFloat(figure.value);
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 0;
}

const METHOD_LABEL: Record<string, string> = {
  middle_of_three_lower_of_two: "Middle of three scores, the lower of two",
};

/** The representative score's method, in words. An unknown method is shown as its setting name. */
export const methodLabel = (method: string): string => METHOD_LABEL[method] ?? humanize(method);

/** "monthly_payments_revolving" -> "Revolving accounts"; "monthly_payments_total" -> "All accounts". */
export function paymentLabel(name: string): string {
  const kind = name.replace(/^monthly_payments_/, "");
  return kind === "total" ? "All accounts" : `${accountTypeLabel(kind)} accounts`;
}

/** The report lines an account came from, kept short: "p1-L11 to p1-L14", or the one or two lines named. */
export function lineRange(lineIds: string[]): string {
  if (lineIds.length === 0) return "";
  if (lineIds.length <= 2) return lineIds.join(", ");
  return `${lineIds[0]} to ${lineIds[lineIds.length - 1]}`;
}

/** The late payments on an account by how late they were: ["1 × 30-day"]. Empty when there are none. */
export function lateCounts(t: Pick<CreditTradeline, "late_30" | "late_60" | "late_90">): string[] {
  return [
    ...(t.late_30 > 0 ? [`${t.late_30} × 30-day`] : []),
    ...(t.late_60 > 0 ? [`${t.late_60} × 60-day`] : []),
    ...(t.late_90 > 0 ? [`${t.late_90} × 90-day`] : []),
  ];
}

/** Is there an amount past due? Reads the text only ("0.00" is none), so nothing is parsed or rounded. */
export const hasPastDue = (pastDue: string | null | undefined): boolean => !!pastDue && !/^0*(\.0*)?$/.test(pastDue);

/** A remark worth showing: the report writes "none" when there is nothing to say. */
export const hasRemark = (remarks: string | null | undefined): boolean => {
  const r = (remarks ?? "").trim().toLowerCase();
  return r !== "" && r !== "none";
};
