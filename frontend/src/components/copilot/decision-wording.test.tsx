import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { CommunicationsWorkspace } from "@/components/communications/communications-workspace";
import { PipelineWorkspace } from "@/components/pipeline/pipeline-workspace";
import { RecommendationWorkspace } from "@/components/recommendation/recommendation-workspace";
import { recordCaseEvent, reviewDraft } from "@/lib/api";
import { ANGELA_CASE_ID, DANIEL_CASE_ID, mockCases } from "@/mocks/data";
import {
  confirmProfileItemMock,
  createDraftMock,
  getLatestLmMock,
  getPipelineMock,
  overrideConditionMock,
  resetMockStore,
  runCompletenessMock,
  runCopilotMock,
  signOffMock,
  startPipelineMock,
} from "@/mocks/store";
import { UnderwritingCopilotWorkspace } from "./underwriting-copilot-workspace";

// CLAUDE.md rule 3: people make every decision, so no screen says approve, deny, offer, eligible or
// qualifies, even to say "never". The agent screens and the loss mitigation pipeline screens are rendered the way a reviewer uses them (report,
// expanded cards, open windows, the sign-off) and every word they show, and every label a screen reader
// would read, is scanned.
const BANNED = /approv|deny|denied|denial|eligib|qualif|\boffer/i;

/** Text on the page, plus the words in attributes that are read aloud or shown on hover. */
function everythingShown(): string {
  const parts: string[] = [document.body.textContent ?? ""];
  document.body.querySelectorAll("[aria-label],[title],[placeholder],[alt]").forEach((el) => {
    for (const name of ["aria-label", "title", "placeholder", "alt"]) {
      const value = el.getAttribute(name);
      if (value) parts.push(value);
    }
  });
  return parts.join("\n");
}

const expectNoDecisionWords = () => {
  const text = everythingShown();
  const hit = text.match(BANNED);
  expect(hit ? text.slice(Math.max(0, hit.index! - 60), hit.index! + 60) : null).toBeNull();
};

beforeEach(() => resetMockStore());

describe("the scan itself", () => {
  it("catches each decision word, in any case, and lets the review words through", () => {
    for (const word of ["Approved", "deny", "Denied", "eligible", "Eligibility", "qualifies", "Qualifying", "We offer", "offers"]) {
      expect(BANNED.test(word)).toBe(true);
    }
    for (const word of ["Records a review. Not a decision.", "Met", "Not met", "Needs confirmation", "coffee"]) {
      expect(BANNED.test(word)).toBe(false);
    }
  });
});

describe("decision wording on the Underwriting copilot", () => {
  it("shows none of the decision words in the report, the conditions, the windows or the sign-off", async () => {
    runCopilotMock("underwriting", DANIEL_CASE_ID, 0);
    runCopilotMock("underwriting", DANIEL_CASE_ID, 0); // a later run: every agent succeeds
    render(<UnderwritingCopilotWorkspace cases={mockCases.filter((c) => c.id === DANIEL_CASE_ID)} pillarSlug="underwriting" />);
    await screen.findByRole("heading", { name: "Suggested conditions" });
    expectNoDecisionWords();

    // Every window a reviewer can open.
    fireEvent.click(screen.getByRole("button", { name: "Reject condition 1" }));
    await screen.findByRole("dialog");
    expectNoDecisionWords();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Edit condition 2" }));
    await screen.findByRole("dialog");
    expectNoDecisionWords();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Add condition" }));
    await screen.findByRole("dialog");
    expectNoDecisionWords();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // A cited guideline passage.
    fireEvent.click(screen.getAllByRole("button", { name: "Guideline passage" })[0]);
    await screen.findByText(/Overtime and bonus income may be counted when the borrower/);
    expectNoDecisionWords();
  });

  it("shows none of them once every condition has a decision and the review is signed off", async () => {
    runCopilotMock("underwriting", DANIEL_CASE_ID, 0);
    runCopilotMock("underwriting", DANIEL_CASE_ID, 0);
    render(<UnderwritingCopilotWorkspace cases={mockCases.filter((c) => c.id === DANIEL_CASE_ID)} pillarSlug="underwriting" />);
    await screen.findByRole("heading", { name: "Suggested conditions" });
    for (let n = 1; n <= 6; n++) fireEvent.click(screen.getByRole("button", { name: `Accept condition ${n}` }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign off review" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Sign off review" }));
    await screen.findByText(/Review signed off by/);
    expectNoDecisionWords();
  });
});

describe("decision wording on the Loss Mitigation recommendation", () => {
  it("shows none of them in the lender view, the waterfall, the report or the override window", async () => {
    runCopilotMock("lm", ANGELA_CASE_ID, 0);
    runCopilotMock("lm", ANGELA_CASE_ID, 0);
    render(<RecommendationWorkspace cases={mockCases.filter((c) => c.id === ANGELA_CASE_ID)} />);
    await screen.findByRole("heading", { name: "Waterfall" });
    await screen.findByRole("heading", { name: "Sign off review" });
    await screen.findByRole("heading", { name: "Hypothetical what-if scenarios" });
    expect(screen.getByTestId("run-log")).toBeInTheDocument();
    expectNoDecisionWords();

    // Open every option card, as a reviewer reading the conditions would.
    for (const button of screen.getAllByRole("button", { name: /^Show conditions for / })) fireEvent.click(button);
    expectNoDecisionWords();

    fireEvent.click(screen.getAllByRole("button", { name: /^Override / })[0]);
    await screen.findByRole("dialog");
    expectNoDecisionWords();
  });
});

describe("decision wording on the Loss Mitigation pipeline screens", () => {
  const angela = mockCases.filter((c) => c.id === ANGELA_CASE_ID);
  const received = () => recordCaseEvent(ANGELA_CASE_ID, { kind: "application_received", event_date: "2026-10-14" });
  const closeDialog = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  };

  it("shows none of them in the stages, the event log, the intake or the compliance clock", async () => {
    await received();
    startPipelineMock(ANGELA_CASE_ID, 0); // a pass that has long reached its pause
    render(<PipelineWorkspace cases={angela} pillar="loss_mitigation" />);
    await screen.findByRole("list", { name: "Events" });
    await screen.findByTestId("date-application_received");
    await screen.findByTestId("timing-acknowledge_application");
    expectNoDecisionWords();

    fireEvent.click(screen.getByRole("button", { name: "Override hold: Release of: Borrower status update" }));
    await screen.findByRole("dialog");
    expectNoDecisionWords();
    await closeDialog();

    fireEvent.click(screen.getByRole("button", { name: "Open passage reg-x-1024-41.b" }));
    await screen.findByRole("dialog");
    expectNoDecisionWords();
  });

  it("shows none of them in the three communications, their records or the text to copy", async () => {
    runCompletenessMock(ANGELA_CASE_ID, "pillar2-hardship@1", 0);
    runCopilotMock("lm", ANGELA_CASE_ID, 0);
    for (const type of ["case_summary", "missing_document_request", "borrower_status_update"] as const) {
      const { draft_id } = createDraftMock(ANGELA_CASE_ID, type, 0);
      await reviewDraft(ANGELA_CASE_ID, draft_id, 1);
    }
    render(<CommunicationsWorkspace cases={angela} />);
    for (const name of ["Internal case summary", "Missing-document request", "Borrower status update"]) {
      fireEvent.click(await screen.findByRole("button", { name: `Open ${name}` }));
      await waitFor(() => expect(within(screen.getByTestId("draft")).getByRole("heading", { name })).toBeInTheDocument());
      expectNoDecisionWords();
      fireEvent.click(screen.getByRole("button", { name: "Record release" }));
      await screen.findByTestId("copy-box");
      expectNoDecisionWords();
    }
  });

  it("shows none of them while the recommendation waits for a second reviewer", async () => {
    // Demo jobs started this long ago are over by the time they are read.
    const pass = (at: number) => {
      startPipelineMock(ANGELA_CASE_ID, at);
      getPipelineMock(ANGELA_CASE_ID);
    };
    pass(0);
    for (const key of ["primary_reason", "onset", "duration", "intent"] as const) {
      confirmProfileItemMock(ANGELA_CASE_ID, { key, action: "confirm" }, 600_000);
    }
    getPipelineMock(ANGELA_CASE_ID);
    const condition = getLatestLmMock(ANGELA_CASE_ID).waterfall[1].conditions[0];
    overrideConditionMock(ANGELA_CASE_ID, condition.id, { status: "met", reason: "Seen on paper." });
    pass(1_200_000); // research and report written again
    signOffMock("lm", ANGELA_CASE_ID);
    render(<RecommendationWorkspace cases={angela} />);
    await screen.findByText("Waiting for a second reviewer");
    expectNoDecisionWords();

    fireEvent.click(screen.getByRole("button", { name: "Return with a reason" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Check the override." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Return report" }));
    await within(dialog).findByText(/different person/);
    expectNoDecisionWords();
  });
});
