import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SignOffBar } from "@/components/copilot/sign-off-bar";
import { getComplianceClock, overrideTimingHold, recordCaseEvent } from "@/lib/api";
import type { ComplianceClock } from "@/lib/clock-types";
import { ANGELA_CASE_ID } from "@/mocks/data";
import { resetMockStore } from "@/mocks/store";
import { ComplianceClockPanel } from "./compliance-clock-panel";
import { HoldNotice } from "./hold-notice";

// The demo calls, wrapped so that a held sign-off can be staged: no shipped rule holds one.
vi.mock("@/lib/api", async (original) => {
  const real = await original<typeof import("@/lib/api")>();
  return { ...real, getComplianceClock: vi.fn(real.getComplianceClock), overrideTimingHold: vi.fn(real.overrideTimingHold) };
});

const BLOCKED = /\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b/i;
const ACKNOWLEDGE = "timing-acknowledge_application";
const RELEASE = "Release of: Borrower status update";

const receive = () => recordCaseEvent(ANGELA_CASE_ID, { kind: "application_received", event_date: "2026-10-14" });

function giveReason(text: string, confirm: string) {
  fireEvent.change(screen.getByLabelText("Reason (required)"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: confirm }));
}

beforeEach(() => {
  resetMockStore();
  vi.clearAllMocks();
});

describe("ComplianceClockPanel", () => {
  it("shows the date in use, the notice and an item with its status, passage and working", async () => {
    await receive();
    const { container } = render(<ComplianceClockPanel caseId={ANGELA_CASE_ID} version={0} />);

    const item = await screen.findByTestId(ACKNOWLEDGE);
    expect(screen.getByText(/Date in use: .*reference date/)).toBeInTheDocument();
    expect(screen.getByText("Not legal advice; confirm with your compliance team.")).toBeInTheDocument();
    expect(within(item).getByText("Open")).toBeInTheDocument();
    expect(within(item).getByText(/^Due /)).toBeInTheDocument();
    expect(within(item).getByRole("button", { name: "Open passage reg-x-1024-41.b" })).toBeInTheDocument();
    expect(within(item).getByRole("button", { name: /Show working for/ })).toBeInTheDocument();
    expect(within(item).getByText("Check whether a sale is scheduled.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(BLOCKED);
  });

  it("overrides a hold with a reason and keeps it visible", async () => {
    await receive();
    const onChanged = vi.fn();
    render(<ComplianceClockPanel caseId={ANGELA_CASE_ID} version={0} onChanged={onChanged} />);

    fireEvent.click(await screen.findByRole("button", { name: `Override hold: ${RELEASE}` }));
    giveReason("Sent by post.", "Save override");

    expect(await screen.findByText(/hold overridden$/)).toBeInTheDocument();
    expect(screen.getByText(/Reason: Sent by post\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Override hold: ${RELEASE}` })).toBeNull();
    expect(onChanged).toHaveBeenCalled();
  });

  it("marks an item dealt with", async () => {
    await receive();
    render(<ComplianceClockPanel caseId={ANGELA_CASE_ID} version={0} />);

    const item = await screen.findByTestId(ACKNOWLEDGE);
    fireEvent.click(within(item).getByRole("button", { name: /Mark dealt with/ }));
    giveReason("Letter sent.", "Save");

    expect(await screen.findByText("Dealt with")).toBeInTheDocument();
  });
});

describe("holds beside the held step", () => {
  const held = async (): Promise<ComplianceClock> => {
    await receive();
    const real = await getComplianceClock(ANGELA_CASE_ID);
    const [first, ...rest] = real.items;
    return { ...real, items: [{ ...first, holds: [{ step: "sign_off", draft_type: null, overridden: false }] }, ...rest] };
  };

  it("holds the sign-off until the hold is overridden", async () => {
    const clock = await held();
    vi.mocked(getComplianceClock).mockResolvedValueOnce(clock);
    vi.mocked(overrideTimingHold).mockResolvedValueOnce({ ...clock, items: [] });
    render(<SignOffBar signOffs={[]} reportStatus="draft" holdCaseId={ANGELA_CASE_ID} onSignOff={vi.fn()} />);

    expect(await screen.findByTestId("hold-notice")).toHaveTextContent("Recording your review is on hold");
    const button = screen.getByRole("button", { name: "Sign off review" });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Override hold" }));
    giveReason("Reviewed early.", "Save override");

    await waitFor(() => expect(button).toBeEnabled());
    expect(overrideTimingHold).toHaveBeenCalledWith(ANGELA_CASE_ID, clock.items[0].id, { step: "sign_off", draft_type: null, reason: "Reviewed early." });
  });

  it("names the communication whose release is held", async () => {
    await receive();
    render(<HoldNotice caseId={ANGELA_CASE_ID} step="release" draftType="borrower_status_update" version={0} />);

    expect(await screen.findByTestId("hold-notice")).toHaveTextContent(`${RELEASE} is on hold`);
  });
});
