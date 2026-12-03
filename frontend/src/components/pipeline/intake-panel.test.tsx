import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getIntake, recordCaseEvent } from "@/lib/api";
import { ApiError } from "@/lib/api-error";
import { toIntake } from "@/lib/intake-real";
import { ANGELA_CASE_ID } from "@/mocks/data";
import { resetMockStore } from "@/mocks/store";
import { IntakePanel } from "./intake-panel";

// The demo calls, wrapped so that a failure can be staged.
vi.mock("@/lib/api", async (original) => {
  const real = await original<typeof import("@/lib/api")>();
  return { ...real, getIntake: vi.fn(real.getIntake), recordCaseEvent: vi.fn(real.recordCaseEvent) };
});

const BLOCKED = /\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b/i;
const onRecorded = vi.fn();
const renderPanel = () => render(<IntakePanel caseId={ANGELA_CASE_ID} onRecorded={onRecorded} />);

async function record(day: string) {
  fireEvent.change(await screen.findByLabelText("Date"), { target: { value: day } });
  fireEvent.click(screen.getByRole("button", { name: "Record date" }));
}

beforeEach(() => {
  resetMockStore();
  vi.clearAllMocks();
});

describe("IntakePanel", () => {
  it("shows a loading state, then the investor, loan status and rule set with their sources", async () => {
    renderPanel();
    expect(screen.getByRole("status", { name: "Loading the intake" })).toBeInTheDocument();

    expect(await screen.findByText("No dates recorded yet.")).toBeInTheDocument();
    const panel = screen.getByTestId("intake");
    expect(panel).toHaveTextContent("Sample Investor A");
    expect(panel).toHaveTextContent("5,160.00 USD");
    expect(panel).toHaveTextContent("Loan status source: Simulated servicing record (demo data)");
    expect(panel).toHaveTextContent("Rule set source:");
    expect(panel).toHaveTextContent("illustrative");
    expect(panel.textContent).not.toMatch(BLOCKED);
  });

  it("records a request, then corrects it with a reason and keeps the earlier value", async () => {
    renderPanel();
    await record("2026-10-14");

    const row = await screen.findByTestId("date-application_received");
    expect(row).toHaveTextContent("14 Oct 2026");
    expect(row).toHaveTextContent("Recorded by Demo Specialist");
    expect(onRecorded).toHaveBeenCalledTimes(1);

    fireEvent.click(within(row).getByRole("button", { name: "Correct Request for assistance received" }));
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.change(dialog.getByLabelText("Correct date (YYYY-MM-DD)"), { target: { value: "2026-10-12" } });
    expect(dialog.getByRole("button", { name: "Save correction" })).toBeDisabled();
    fireEvent.change(dialog.getByLabelText("Reason (required)"), { target: { value: "Typed wrongly." } });
    fireEvent.click(dialog.getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(screen.getByTestId("date-application_received")).toHaveTextContent("Reason: Typed wrongly."));
    const corrected = screen.getByTestId("date-application_received");
    expect(corrected).toHaveTextContent("12 Oct 2026");
    expect(corrected).toHaveTextContent("Earlier values (1)");
    expect(corrected).toHaveTextContent("14 Oct 2026");
    expect(onRecorded).toHaveBeenCalledTimes(2);
  });

  it("says why a date was not recorded, and offers a retry when the intake does not load", async () => {
    vi.mocked(getIntake).mockRejectedValueOnce(new ApiError(503, "The service is not available."));
    renderPanel();
    expect(await screen.findByText("The service is not available.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retry|try again/i }));

    vi.mocked(recordCaseEvent).mockRejectedValueOnce(new ApiError(409, "A value of this kind is already recorded."));
    await record("2026-10-14");
    expect(await screen.findByRole("alert")).toHaveTextContent("already recorded");
    expect(onRecorded).not.toHaveBeenCalled();
  });

  it("assumes no investor or rule set without a loan record", () => {
    const shown = toIntake({ loan_record: null, rule_set: null, rule_set_source: null, message: "No loan record.", events: [] });
    expect(shown.rule_set).toBeNull();
    expect(shown.loan_record).toBeNull();
  });
});
