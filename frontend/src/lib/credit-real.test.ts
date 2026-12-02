import { describe, expect, it } from "vitest";
import { DANIEL_CASE_ID } from "@/mocks/data";
import { realDanielCredit, SAMPLE_CREDIT_DOCUMENT_ID } from "@/mocks/credit";
import { creditFigureText } from "./credit";
import { toCreditAnalysis } from "./credit-real";

// The sample is written in the backend's own shape (backend/app/api/schemas/credit.py) with the figures of
// Daniel Reyes's sample report, so these tests check the translation the real answer goes through.
const analysis = () => toCreditAnalysis(realDanielCredit(), DANIEL_CASE_ID);
const line = (name: string) => analysis().tradelines.find((t) => t.creditor.startsWith(name))!;

describe("toCreditAnalysis: the scores", () => {
  it("keeps every score and picks out the representative one, 705, with its method and working", () => {
    const a = analysis();
    expect(a.scores.map((s) => [s.bureau, s.score, s.is_representative])).toEqual([
      ["Bureau A", 712, false],
      ["Bureau B", 698, false],
      ["Bureau C", 705, true],
    ]);
    expect(a.representative?.score).toBe(705);
    expect(a.representative?.bureau).toBe("Bureau C");
    expect(a.representative?.method).toBe("middle_of_three_lower_of_two");
    expect(creditFigureText(a.representative?.figure)).toBe("705");
    // The step lists the bureau scores and keeps the backend's own sentence as the note.
    expect(a.representative?.figure.working).toEqual([
      {
        label: "Middle of three scores, the lower of two",
        formula: "Bureau A 712, Bureau B 698, Bureau C 705",
        result: "705",
        note: "Scores 712, 698, 705: the middle of the scores is 705",
      },
    ]);
  });

  it("falls back to the backend's sentence when it names no inputs for the representative score", () => {
    const real = realDanielCredit();
    real.representative!.calculation.inputs = {};
    const step = toCreditAnalysis(real, DANIEL_CASE_ID).representative!.figure.working[0];
    expect(step.formula).toBe("Scores 712, 698, 705: the middle of the scores is 705");
    expect(step.result).toBe("705");
  });

  it("has no representative score when the backend sends none", () => {
    const real = realDanielCredit();
    real.representative = null;
    expect(toCreditAnalysis(real, DANIEL_CASE_ID).representative).toBeNull();
  });
});

describe("toCreditAnalysis: accounts", () => {
  it("shows a utilization as the backend's own percentage, never a ratio times 100", () => {
    const northgate = line("Northgate");
    expect(northgate.utilization).toMatchObject({ value: "36.75", unit: "percent" });
    expect(creditFigureText(northgate.utilization)).toBe("36.75%");
    expect(northgate.utilization?.working[0].formula).toBe("2,940.00 / 8,000.00");
    expect(northgate.utilization?.working[0].result).toBe("36.75%");
    expect(northgate.utilization_over_review_level).toBe(true);
  });

  it("only revolving accounts have a utilization", () => {
    expect(line("Lakeshore").utilization).toBeNull();
    expect(line("Brightpath").utilization).toBeNull();
    expect(line("Cardinal").utilization_over_review_level).toBe(false);
    expect(creditFigureText(line("Cardinal").utilization)).toBe("20.67%");
  });

  it("keeps the late payment on Northgate, 19 months ago, inside the lookback", () => {
    const northgate = line("Northgate");
    expect([northgate.late_30, northgate.late_60, northgate.late_90]).toEqual([1, 0, 0]);
    expect(northgate.last_late_on).toBe("2025-03-05");
    expect(northgate.late_in_lookback).toBe(true);
    expect(northgate.months_since_last_late).toMatchObject({ value: "19", unit: "months" });
    expect(creditFigureText(northgate.months_since_last_late)).toBe("19 months");
    expect(line("Cardinal").months_since_last_late).toBeNull();
  });

  it("keeps amounts as the backend wrote them", () => {
    const harbor = line("Harbor");
    expect([harbor.balance, harbor.credit_limit, harbor.monthly_payment, harbor.past_due]).toEqual(["300.00", "2000.00", "35.00", "0.00"]);
    expect(harbor.remarks).toBe("new account");
    expect(line("Lakeshore").credit_limit).toBeNull();
  });
});

describe("toCreditAnalysis: totals, payments, inquiries", () => {
  it("shows the total revolving utilization, 28.00%, with its working", () => {
    const total = analysis().total_revolving_utilization;
    expect(creditFigureText(total)).toBe("28.00%");
    expect(total?.working[0].formula).toBe("4,480.00 / 16,000.00");
  });

  it("names each monthly payment total, ending with all accounts, 693.00", () => {
    const payments = analysis().payments;
    expect(payments.map((p) => [p.label, creditFigureText(p.figure)])).toEqual([
      ["Installment accounts", "530.00"],
      ["Revolving accounts", "163.00"],
      ["All accounts", "693.00"],
    ]);
    expect(payments[2].figure.working[0].formula).toBe("88.00 + 40.00 + 35.00 + 420.00 + 110.00");
  });

  it("matches the Harbor Retail inquiry to its new account, and says Orion Mortgage has none", () => {
    const [harbor, orion] = analysis().inquiries;
    expect([harbor.creditor, harbor.matched_account, harbor.in_window]).toEqual(["Harbor Retail", "Harbor Retail Card", true]);
    expect([orion.creditor, orion.matched_account, orion.in_window]).toEqual(["Orion Mortgage", null, true]);
  });
});

describe("toCreditAnalysis: flags, summary and the rest", () => {
  it("keeps the flags in the backend's order, with their codes, severity and evidence lines", () => {
    const flags = analysis().flags;
    expect(flags.map((f) => [f.code, f.severity])).toEqual([
      ["CR-I102", "info"],
      ["CR-W101", "warning"],
      ["CR-W102", "warning"],
      ["CR-W103", "warning"],
    ]);
    const utilization = flags.find((f) => f.code === "CR-W101")!;
    expect(utilization.message).toBe("Northgate Card utilization is 36.75%, above the review level of 30.00%.");
    expect(utilization.working).toBeNull(); // the working is on the figure, not the flag
    expect(utilization.evidence[0]).toMatchObject({ label: "Tradeline 001", document_id: SAMPLE_CREDIT_DOCUMENT_ID });
    expect(utilization.evidence[0].line_ids).toEqual(["p1-L11", "p1-L12", "p1-L13"]);
    // An inquiry that matched an account points at both lines.
    expect(flags[0].evidence.map((e) => e.label)).toEqual(["Inquiry 001", "Tradeline 003"]);
  });

  it("has no alerts and no derogatory items in the sample, and keeps the template summary as sent", () => {
    const a = analysis();
    expect(a.alerts).toEqual([]);
    expect(a.derogatory).toEqual([]);
    expect(a.summary).toEqual([
      "One 30-day late payment on Northgate Card, 19 months before the report date.",
      "Northgate Card utilization is 36.75%, above the review level.",
      "The Harbor Retail inquiry matches the new account Harbor Retail Card.",
      "The Orion Mortgage inquiry has no matching account.",
    ]);
  });

  it("keeps the sample tag and the note that says it decides nothing, and labels the settings illustrative", () => {
    const a = analysis();
    expect(a.tag).toBe("Sample credit report (simulated). No credit bureau was contacted.");
    expect(a.note).toBe("Says what the report shows and flags it for a person to look at. It makes no credit decision.");
    expect(a.settings_label).toBe("illustrative");
    expect(a.run_at).toBe("2026-11-26T09:00:00.000Z");
  });

  it("takes the report's document from the evidence, so a line can be opened", () => {
    expect(analysis().document_id).toBe(SAMPLE_CREDIT_DOCUMENT_ID);
    expect(toCreditAnalysis(realDanielCredit({ documentId: null }), DANIEL_CASE_ID).document_id).toBeNull();
  });

  it("moves fraud alerts, freezes and consumer statements to alerts, which the backend lists first", () => {
    const real = realDanielCredit();
    real.alerts = [
      {
        id: "alert-1",
        code: "CR-W105",
        severity: "warning",
        message: "Alerts on the credit report: Initial fraud alert.",
        status: "open",
        working: null,
        refs: [{ document_id: SAMPLE_CREDIT_DOCUMENT_ID, field: "alerts", line_ids: ["p1-L5"] }],
      },
    ];
    const a = toCreditAnalysis(real, DANIEL_CASE_ID);
    expect(a.alerts.map((f) => f.code)).toEqual(["CR-W105"]);
    expect(a.flags.some((f) => f.code === "CR-W105")).toBe(false);
  });

  it("uses the start time when the run has not finished, and shows an authoritative label only if every setting is", () => {
    const real = realDanielCredit();
    real.finished_at = null;
    real.config_versions = { thresholds: { label: "authoritative" }, checklists: { label: "illustrative" } };
    const a = toCreditAnalysis(real, DANIEL_CASE_ID);
    expect(a.run_at).toBe(real.started_at);
    expect(a.settings_label).toBe("illustrative");
  });
});
