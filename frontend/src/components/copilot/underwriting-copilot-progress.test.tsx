import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "@/components/shared/toast";
import { ApiError } from "@/lib/api-error";
import type { Job } from "@/lib/types";
import { startRun, underwritingAt } from "@/mocks/copilot";
import { DANIEL_CASE_ID, mockCases } from "@/mocks/data";

// The screen's own behaviour is under test, so the API layer is staged: the report is the previous one, the
// start answers with a job, and the job's progress is whatever each test says.
vi.mock("@/lib/api", () => ({
  USE_MOCKS: true,
  getLatestUnderwritingReport: vi.fn(),
  runUnderwritingReport: vi.fn(),
  rerunUnderwritingAgent: vi.fn(),
  decideUnderwritingCondition: vi.fn(),
  addUnderwritingCondition: vi.fn(),
  signOffUnderwriting: vi.fn(),
  getGuidelinePassage: vi.fn(),
  getJob: vi.fn(),
}));
import { getJob, getLatestUnderwritingReport, runUnderwritingReport } from "@/lib/api";
import { UnderwritingCopilotWorkspace } from "./underwriting-copilot-workspace";

const latest = vi.mocked(getLatestUnderwritingReport);
const start = vi.mocked(runUnderwritingReport);
const jobOf = vi.mocked(getJob);

const NOW = Date.now();
/** The report on the screen before the run: finished, so it looks like there is nothing going on. */
const finished = () => underwritingAt(startRun("underwriting", DANIEL_CASE_ID, 0, false), NOW);

const job = (status: Job["status"], stage: string | null, progress: number, error: string | null = null): Job =>
  ({ id: "job-1", kind: "underwriting_agents", status, stage, progress, error }) as Job;

beforeEach(() => {
  for (const m of [latest, start, jobOf]) m.mockReset();
});

const renderScreen = () =>
  render(
    <ToastProvider>
      <UnderwritingCopilotWorkspace cases={mockCases.filter((c) => c.id === DANIEL_CASE_ID)} pillarSlug="underwriting" />
    </ToastProvider>,
  );

const press = async () => {
  fireEvent.click(await screen.findByRole("button", { name: /Run again|Run copilot/ }));
};

describe("the Underwriting copilot while a run is going", () => {
  it("shows no progress before a run is started", async () => {
    latest.mockResolvedValue(finished());
    renderScreen();

    expect(await screen.findByRole("button", { name: "Run again" })).toBeEnabled();
    expect(screen.queryByTestId("run-progress")).not.toBeInTheDocument();
  });

  it("shows the step and a progress bar as soon as the run is started, though the report on screen looks finished", async () => {
    latest.mockResolvedValue(finished());
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("running", "researching", 0.3));
    renderScreen();

    await press();

    const panel = await screen.findByTestId("run-progress"); // there at once, before the job has answered
    expect(await within(panel).findByText("Searching the guidelines")).toBeInTheDocument();
    const bar = within(panel).getByRole("progressbar", { name: "Progress of the run" });
    expect(bar).toHaveAttribute("aria-valuenow", "30");
    expect(within(panel).getByText(/The report below is the previous one/)).toBeInTheDocument();
    expect(start).toHaveBeenCalledWith(DANIEL_CASE_ID);
    // And the button says it is busy, so a second click cannot start a second run.
    expect(screen.getByRole("button", { name: "Running…" })).toBeDisabled();
  });

  it("says which analysis is running first, before the agents start", async () => {
    latest.mockResolvedValue(finished());
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("running", "running credit analysis", 0.05));
    renderScreen();

    await press();

    expect(await screen.findByText("Running the credit analysis first")).toBeInTheDocument();
  });

  it("says it is waiting while the job is queued and has no stage yet", async () => {
    latest.mockResolvedValue(finished());
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("queued", null, 0));
    renderScreen();

    await press();

    expect(await screen.findByText("Waiting to start")).toBeInTheDocument();
  });

  it("takes the progress away and shows the new report when the job succeeds", async () => {
    latest.mockResolvedValue(finished());
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("succeeded", "done", 1));
    renderScreen();
    await screen.findByRole("button", { name: "Run again" });

    await press();

    await waitFor(() => expect(screen.queryByTestId("run-progress")).not.toBeInTheDocument());
    expect(latest.mock.calls.length).toBeGreaterThanOrEqual(2); // it asked for the new report
    expect(await screen.findByRole("button", { name: "Run again" })).toBeEnabled();
  });

  it("shows the job's reason, and no progress, when the job fails", async () => {
    latest.mockResolvedValue(finished());
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("failed", "inputs", 0.02, "No documents have been read for this case yet, so there is nothing to analyse."));
    renderScreen();

    await press();

    expect(await screen.findByRole("alert")).toHaveTextContent(/No documents have been read for this case yet/);
    expect(screen.queryByTestId("run-progress")).not.toBeInTheDocument();
  });

  it("shows a start that is refused, with no progress", async () => {
    latest.mockResolvedValue(finished());
    start.mockRejectedValue(new ApiError(503, "The request was saved but could not be queued. Please try again."));
    renderScreen();

    await press();

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not be queued/);
    expect(screen.queryByTestId("run-progress")).not.toBeInTheDocument();
    expect(jobOf).not.toHaveBeenCalled();
  });

  it("on a first run, with no report yet, says the report will appear here", async () => {
    latest.mockRejectedValue(new ApiError(404, "No report yet"));
    start.mockResolvedValue("job-1");
    jobOf.mockResolvedValue(job("running", "planning", 0.1));
    renderScreen();

    await press();

    const panel = await screen.findByTestId("run-progress");
    expect(within(panel).getByText("Planning the research")).toBeInTheDocument();
    expect(within(panel).getByText(/The report appears here when the run finishes/)).toBeInTheDocument();
    expect(within(panel).queryByText(/the previous one/)).not.toBeInTheDocument();
  });
});
