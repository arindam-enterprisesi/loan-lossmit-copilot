import { describe, expect, it } from "vitest";
import {
  accountTypeLabel,
  barWidth,
  creditFigureText,
  hasPastDue,
  hasRemark,
  lateCounts,
  lineRange,
  methodLabel,
  paymentLabel,
} from "./credit";
import type { CreditFigure } from "./credit-types";

const figure = (value: string, unit: CreditFigure["unit"]): CreditFigure => ({ value, unit, working: [], evidence: [] });

describe("creditFigureText", () => {
  it("writes each kind of figure the way a person reads it", () => {
    expect(creditFigureText(figure("36.75", "percent"))).toBe("36.75%");
    expect(creditFigureText(figure("2940.00", "money"))).toBe("2,940.00");
    expect(creditFigureText(figure("705", "score"))).toBe("705");
    expect(creditFigureText(figure("19", "months"))).toBe("19 months");
  });

  it("says one month for one, and drops empty decimals the backend may send on whole numbers", () => {
    expect(creditFigureText(figure("1", "months"))).toBe("1 month");
    expect(creditFigureText(figure("705.00", "score"))).toBe("705");
    expect(creditFigureText(figure("19.0", "months"))).toBe("19 months");
  });

  it("shows a dash when there is no figure", () => {
    expect(creditFigureText(null)).toBe("—");
    expect(creditFigureText(undefined)).toBe("—");
  });
});

describe("barWidth", () => {
  it("is the percentage the backend wrote, kept between 0 and 100", () => {
    expect(barWidth(figure("36.75", "percent"))).toBe(36.75);
    expect(barWidth(figure("128.00", "percent"))).toBe(100);
    expect(barWidth(figure("-5", "percent"))).toBe(0);
  });

  it("is empty for anything that is not a percentage, or not a number", () => {
    expect(barWidth(figure("2940.00", "money"))).toBe(0);
    expect(barWidth(figure("n/a", "percent"))).toBe(0);
    expect(barWidth(null)).toBe(0);
  });
});

describe("wording", () => {
  it("names the representative score's method, and shows an unknown one as its setting name", () => {
    expect(methodLabel("middle_of_three_lower_of_two")).toBe("Middle of three scores, the lower of two");
    expect(methodLabel("highest_of_two")).toBe("Highest of two");
  });

  it("names the monthly payment totals", () => {
    expect(paymentLabel("monthly_payments_revolving")).toBe("Revolving accounts");
    expect(paymentLabel("monthly_payments_installment")).toBe("Installment accounts");
    expect(paymentLabel("monthly_payments_total")).toBe("All accounts");
    expect(paymentLabel("monthly_payments_other")).toBe("Other accounts");
  });

  it("names account types, and shows an unknown one in words", () => {
    expect(accountTypeLabel("revolving")).toBe("Revolving");
    expect(accountTypeLabel("line_of_credit")).toBe("Line of credit");
  });
});

describe("lineRange", () => {
  it("names one or two lines, and a longer run by its ends", () => {
    expect(lineRange([])).toBe("");
    expect(lineRange(["p1-L9"])).toBe("p1-L9");
    expect(lineRange(["p1-L7", "p1-L8"])).toBe("p1-L7, p1-L8");
    expect(lineRange(["p1-L11", "p1-L12", "p1-L13", "p1-L14"])).toBe("p1-L11 to p1-L14");
  });
});

describe("lateCounts", () => {
  it("lists only the kinds of late payment there are", () => {
    expect(lateCounts({ late_30: 1, late_60: 0, late_90: 0 })).toEqual(["1 × 30-day"]);
    expect(lateCounts({ late_30: 2, late_60: 1, late_90: 3 })).toEqual(["2 × 30-day", "1 × 60-day", "3 × 90-day"]);
    expect(lateCounts({ late_30: 0, late_60: 0, late_90: 0 })).toEqual([]);
  });
});

describe("hasPastDue and hasRemark", () => {
  it("reads the text only: 0.00 is no amount past due", () => {
    expect(hasPastDue("0.00")).toBe(false);
    expect(hasPastDue("0")).toBe(false);
    expect(hasPastDue("")).toBe(false);
    expect(hasPastDue(null)).toBe(false);
    expect(hasPastDue("125.50")).toBe(true);
  });

  it("treats the report's 'none' as no remark", () => {
    expect(hasRemark("none")).toBe(false);
    expect(hasRemark("None ")).toBe(false);
    expect(hasRemark("")).toBe(false);
    expect(hasRemark("new account")).toBe(true);
  });
});
