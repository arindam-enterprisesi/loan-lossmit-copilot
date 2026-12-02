import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api-error";
import { toCreditAnalysis } from "@/lib/credit-real";
import { realDanielCredit, SAMPLE_CREDIT_DOCUMENT_ID } from "@/mocks/credit";
import { DANIEL_CASE_ID, mockCases } from "@/mocks/data";

// The mock backend always answers well, so failures are staged by replacing the API layer.
vi.mock("@/lib/api", () => ({
  USE_MOCKS: true,
  getLatestCreditAnalysis: vi.fn(),
  runCreditAnalysis: vi.fn(),
  getJob: vi.fn(),
}));
import { getJob, getLatestCreditAnalysis, runCreditAnalysis } from "@/lib/api";
import { CreditWorkspace } from "./credit-workspace";

const latest = vi.mocked(getLatestCreditAnalysis);
const run = vi.mocked(runCreditAnalysis);
const job = vi.mocked(getJob);

const analysis = () => toCreditAnalysis(realDanielCredit(), DANIEL_CASE_ID);

beforeEach(() => {
  for (const m of [latest, run, job]) m.mockReset();
});

const renderScreen = () => render(<CreditWorkspace cases={mockCases.filter((c) => c.id === DANIEL_CASE_ID)} pillarSlug="underwriting" />);

describe("CreditWorkspace while loading", () => {
  it("shows skeletons until the answer comes, and does not say nothing has been run", () => {
    latest.mockReturnValue(new Promise(() => {}));
    renderScreen();
    expect(screen.getByRole("status", { name: "Loading the credit analysis" })).toBeInTheDocument();
    expect(screen.getByRole("status", { name: "Loading the accounts" })).toBeInTheDocument();
    expect(screen.queryByText(/No credit analysis yet/)).not.toBeInTheDocument();
  });
});

describe("CreditWorkspace when something goes wrong", () => {
  it("treats a 404 as normal: nothing has been run yet, and there is no error", async () => {
    latest.mockRejectedValue(new ApiError(404, "No credit analysis has been run for this case"));
    renderScreen();
    expect(await screen.findByText(/No credit analysis yet for/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows an error when the result cannot be loaded, and Try again loads it", async () => {
    latest.mockRejectedValueOnce(new ApiError(500, "Server error"));
    latest.mockResolvedValue(analysis());
    renderScreen();
    expect(await screen.findByRole("alert")).toHaveTextContent("Server error");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("figure-representative")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows an error and re-enables Run when the run cannot start, and Try again runs it again", async () => {
    latest.mockRejectedValue(new ApiError(404, "none"));
    run.mockRejectedValueOnce(new ApiError(503, "The service is busy"));
    run.mockResolvedValue({ id: "j1", status: "queued", progress: 0 } as never);
    job.mockResolvedValue({ id: "j1", status: "running", progress: 0.3 } as never);
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Run analysis" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is busy");
    expect(screen.getByRole("button", { name: "Run analysis" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(run).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("shows the job's error when the analysis fails", async () => {
    latest.mockRejectedValue(new ApiError(404, "none"));
    run.mockResolvedValue({ id: "j1", status: "queued", progress: 0 } as never);
    job.mockResolvedValue({ id: "j1", status: "failed", progress: 0.5, error: "No credit report found" } as never);
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Run analysis" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The analysis failed: No credit report found");
    expect(screen.getByRole("button", { name: "Run analysis" })).toBeEnabled();
  });
});

describe("CreditWorkspace with alerts and derogatory items", () => {
  it("shows fraud alerts first, above everything else, as flags with their report line", async () => {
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
    latest.mockResolvedValue(toCreditAnalysis(real, DANIEL_CASE_ID));
    renderScreen();
    const alerts = await screen.findByRole("heading", { name: "Alerts on the report" });
    const summary = screen.getByRole("heading", { name: "What the report shows" });
    // The alerts come before the summary in the page.
    expect(alerts.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId("flag-CR-W105")).toHaveTextContent("Initial fraud alert");
    // With the report's document known, the line opens the report page.
    expect(within(screen.getByTestId("flag-CR-W105")).getByRole("link", { name: "Alerts" })).toHaveAttribute(
      "href",
      `/underwriting/document-intelligence/${DANIEL_CASE_ID}/${SAMPLE_CREDIT_DOCUMENT_ID}`,
    );
  });

  it("lists a derogatory account with its status and what is past due", async () => {
    const real = realDanielCredit();
    const bad = { ...real.tradelines[3], status: "charged off", past_due: "125.50", derogatory: true };
    real.derogatory = [bad];
    latest.mockResolvedValue(toCreditAnalysis(real, DANIEL_CASE_ID));
    renderScreen();
    const heading = await screen.findByRole("heading", { name: "Derogatory items" });
    const list = within(heading.closest("section")!);
    expect(list.getByText("Lakeshore Auto Finance")).toBeInTheDocument();
    expect(list.getByText(/Installment · charged off · 125\.50 past due/)).toBeInTheDocument();
    expect(list.getByRole("link", { name: "lines p1-L23 to p1-L26" })).toBeInTheDocument();
    expect(screen.queryByText("None found on the report.")).not.toBeInTheDocument();
  });

  it("links the report lines to the credit report's own page when the backend names the document", async () => {
    latest.mockResolvedValue(analysis());
    renderScreen();
    await screen.findByTestId("figure-representative");
    const northgate = within(screen.getByRole("row", { name: /Northgate Card/ }));
    expect(northgate.getByRole("link", { name: "lines p1-L11 to p1-L13" })).toHaveAttribute(
      "href",
      `/underwriting/document-intelligence/${DANIEL_CASE_ID}/${SAMPLE_CREDIT_DOCUMENT_ID}`,
    );
  });
});
