import { beforeEach, describe, expect, it } from "vitest";
import { creditFigureText } from "@/lib/credit";
import { ANGELA_CASE_ID, DANIEL_CASE_ID } from "./data";
import { buildDanielCredit, hasCreditSeed, realDanielCredit } from "./credit";
import { getJobMock, getLatestCreditMock, JOB_QUEUE_MS, JOB_RUN_MS, resetMockStore, runCreditMock } from "./store";

beforeEach(() => resetMockStore());

describe("the demo credit report analysis", () => {
  it("has Daniel's figures from Feature Design 4.8", () => {
    const a = buildDanielCredit("2026-11-26T09:00:00.000Z", "c1");
    expect(creditFigureText(a.representative?.figure)).toBe("705");
    expect(creditFigureText(a.total_revolving_utilization)).toBe("28.00%");
    expect(a.tradelines.find((t) => t.creditor === "Northgate Card")?.utilization?.value).toBe("36.75");
    expect(a.payments.at(-1)?.figure.value).toBe("693.00");
    expect(a.inquiries.map((i) => i.matched_account)).toEqual(["Harbor Retail Card", null]);
    expect(a.flags.map((f) => f.code)).toEqual(["CR-I102", "CR-W101", "CR-W102", "CR-W103"]);
  });

  it("is the same answer in the backend's own shape and in the screen's shape, so demo and real mode agree", () => {
    const real = realDanielCredit({ documentId: null });
    expect(real.scores.map((s) => s.score)).toEqual([712, 698, 705]);
    expect(real.monthly_payments.map((c) => c.name)).toEqual(["monthly_payments_installment", "monthly_payments_revolving", "monthly_payments_total"]);
    expect(real.tradelines).toHaveLength(5);
  });

  it("has no link to a document, because the demo's documents do not include the credit report", () => {
    expect(buildDanielCredit("2026-11-26T09:00:00.000Z", "c1").document_id).toBeNull();
  });

  it("only Daniel's case has a credit report", () => {
    expect(hasCreditSeed(DANIEL_CASE_ID)).toBe(true);
    expect(hasCreditSeed(ANGELA_CASE_ID)).toBe(false);
  });
});

describe("running the demo credit analysis", () => {
  it("answers 404 until a run has finished", () => {
    expect(() => getLatestCreditMock(DANIEL_CASE_ID)).toThrowError(/No credit analysis yet/);
    const job = runCreditMock(DANIEL_CASE_ID, 0);
    expect(job.status).toBe("queued");
    expect(() => getLatestCreditMock(DANIEL_CASE_ID)).toThrowError(/No credit analysis yet/);
  });

  it("queues, runs through its stages, then leaves the result behind", () => {
    const job = runCreditMock(DANIEL_CASE_ID, 0);
    expect(getJobMock(job.id, JOB_QUEUE_MS + 1).stage).toBe("read");
    expect(getJobMock(job.id, JOB_QUEUE_MS + JOB_RUN_MS - 1).stage).toBe("checks");
    expect(getJobMock(job.id, JOB_QUEUE_MS + JOB_RUN_MS).status).toBe("succeeded");

    const a = getLatestCreditMock(DANIEL_CASE_ID);
    expect(a.case_id).toBe(DANIEL_CASE_ID);
    expect(creditFigureText(a.representative?.figure)).toBe("705");
  });

  it("refuses a case with no credit report, as the backend does", () => {
    expect(() => runCreditMock(ANGELA_CASE_ID, 0)).toThrowError(/no credit report/);
  });

  it("hands out a copy, so changing the answer does not change the stored one", () => {
    const job = runCreditMock(DANIEL_CASE_ID, 0);
    getJobMock(job.id, JOB_QUEUE_MS + JOB_RUN_MS);
    getLatestCreditMock(DANIEL_CASE_ID).summary.length = 0;
    expect(getLatestCreditMock(DANIEL_CASE_ID).summary).toHaveLength(4);
  });
});
