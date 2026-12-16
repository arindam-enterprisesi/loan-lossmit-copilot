import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import type { Draft } from "@/lib/drafts-types";
import { ANGELA_CASE_ID, mockCases } from "@/mocks/data";
import { createDraftMock, getDraftMock, resetMockStore, runCompletenessMock, runCopilotMock } from "@/mocks/store";
import { CommunicationsWorkspace } from "./communications-workspace";

beforeEach(() => {
  resetMockStore();
  vi.restoreAllMocks();
});

const angela = mockCases.filter((c) => c.id === ANGELA_CASE_ID);
const BLOCKED = /\b(approve[sd]?|approval|deny|denie[sd]|denial|offer(s|ed)?|eligib\w+|qualif(y|ies|ied))\b/i;

const completeness = () => runCompletenessMock(ANGELA_CASE_ID, "pillar2-hardship@1", 0);

/** A draft that finished being written earlier (a job started at time 0 is long over). */
function earlierDraft(type: Parameters<typeof createDraftMock>[1] = "missing_document_request"): Draft {
  const { draft_id } = createDraftMock(ANGELA_CASE_ID, type, 0);
  return getDraftMock(ANGELA_CASE_ID, draft_id);
}

const renderScreen = () => render(<CommunicationsWorkspace cases={angela} />);
const typeCard = (type: string) => within(screen.getByTestId(`type-${type}`));
const sectionOf = (id: string) => within(screen.getByTestId(`section-${id}`));
const openRequest = async () => fireEvent.click(await screen.findByRole("button", { name: "Open Missing-document request" }));

describe("CommunicationsWorkspace before any draft", () => {
  it("shows the three types with why each cannot be drafted yet, and that nothing is sent", async () => {
    const { container } = renderScreen();
    await screen.findByRole("list", { name: "Communications" });
    expect(typeCard("missing_document_request").getByText(/Completeness has not run/)).toBeInTheDocument();
    expect(typeCard("case_summary").getByText(/The case has no report yet/)).toBeInTheDocument();
    expect(typeCard("borrower_status_update").getByRole("button", { name: "Draft: Borrower status update" })).toBeDisabled();
    expect(screen.getByText(/The system does not send this document/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(BLOCKED);
  });

  it("offers the missing-document request once completeness has listed items, without a report", async () => {
    completeness();
    renderScreen();
    const button = await screen.findByRole("button", { name: "Draft: Missing-document request" });
    expect(button).toBeEnabled();
    expect(screen.getByRole("button", { name: "Draft: Internal case summary" })).toBeDisabled();
    fireEvent.click(button);
    expect(await screen.findByTestId("draft")).toBeInTheDocument();
    expect(within(screen.getByTestId("draft")).getByRole("heading", { name: "Missing-document request" })).toBeInTheDocument();
  });
});

describe("CommunicationsWorkspace with a draft", () => {
  beforeEach(() => {
    completeness();
    earlierDraft();
  });

  it("shows fixed text and lists read only and the written sections editable", async () => {
    const { container } = renderScreen();
    await openRequest();
    await screen.findByTestId("draft");
    expect(sectionOf("outstanding").getByText(/Missing: August 2026/)).toBeInTheDocument();
    expect(sectionOf("outstanding").queryByRole("textbox")).not.toBeInTheDocument();
    expect(sectionOf("disclosures").queryByRole("textbox")).not.toBeInTheDocument();
    expect(sectionOf("why_needed").getByRole("textbox", { name: "Why we need them" })).toBeEnabled();
    expect(sectionOf("why_needed").getByRole("button", { name: "Draft Why we need them again" })).toBeEnabled();
    expect(container.textContent).not.toMatch(BLOCKED);
  });

  it("holds the release until the saved version is reviewed, then shows the text to copy", async () => {
    const { container } = renderScreen();
    await openRequest();
    const release = await screen.findByRole("button", { name: "Record release" });
    expect(release).toBeDisabled();
    expect(screen.getByRole("list", { name: "Why a release cannot be recorded yet" })).toHaveTextContent("Mark this version reviewed");

    fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Record release" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Record release" }));

    const box = within(await screen.findByTestId("copy-box"));
    expect(box.getByText(/The system does not send this document/)).toBeInTheDocument();
    expect(box.getByRole<HTMLTextAreaElement>("textbox", { name: "Text to copy" }).value).toContain("Dear Angela Whitfield,");
    expect(box.getByRole("button", { name: "Copy text" })).toBeEnabled();
    expect(screen.getByRole("list", { name: "Reviews and releases" })).toHaveTextContent("Release recorded: version 1");
    expect(container.textContent).not.toMatch(BLOCKED);
  });

  it("saves an edit as a new version, which the earlier release no longer covers", async () => {
    renderScreen();
    await openRequest();
    fireEvent.click(await screen.findByRole("button", { name: "Mark reviewed" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Record release" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Record release" }));
    await screen.findByTestId("copy-box");

    fireEvent.change(screen.getByRole("textbox", { name: "How to send them" }), { target: { value: "Send every page." } });
    expect(screen.getByText(/Save your changes first/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Record release" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Save How to send them" }));

    await screen.findByText("Version 2");
    expect(screen.queryByTestId("copy-box")).not.toBeInTheDocument();
    const records = screen.getByRole("list", { name: "Reviews and releases" });
    expect(within(records).getAllByText("Made on earlier text or facts")).toHaveLength(2);
    expect(within(screen.getByRole("list", { name: "Version history" })).getByText(/Version 2: Edited by a person/)).toBeInTheDocument();
  });

  it("shows what the checks found beside the section, and each reason a release is held", async () => {
    const base = earlierDraft();
    const held: Draft = {
      ...base,
      state: "reviewed",
      out_of_date: true,
      check_results: [
        { section: "why_needed", check: "promise", detail: "will be reduced", regenerated: true, flagged: true },
        { section: "how_to_send", check: "unmatched_figure", detail: "7", regenerated: true, flagged: false },
      ],
      release_blockers: ["failed_checks", "out_of_date"],
    };
    vi.spyOn(api, "getDraft").mockResolvedValue(held);
    renderScreen();
    await openRequest();
    await screen.findByTestId("draft");
    const found = screen.getByRole("list", { name: "Checks on Why we need them" });
    expect(found).toHaveTextContent("Unresolved");
    expect(found).toHaveTextContent("Reads as a promise or a prediction: will be reduced");
    expect(screen.getByRole("list", { name: "Checks on How to send them" })).toHaveTextContent("Put right on a second writing");
    const reasons = screen.getByRole("list", { name: "Why a release cannot be recorded yet" });
    expect(reasons).toHaveTextContent("A check on this version is still unresolved");
    expect(reasons).toHaveTextContent("The case has changed since this version was written");
    expect(screen.getByTestId("draft-out-of-date")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Record release" })).toBeDisabled();
  });

  it("shows the backend's refusal in its own words", async () => {
    vi.spyOn(api, "reviewDraft").mockRejectedValue(new Error("The draft has changed since you opened it. Reload it."));
    renderScreen();
    await openRequest();
    fireEvent.click(await screen.findByRole("button", { name: "Mark reviewed" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The draft has changed since you opened it");
  });
});

describe("CommunicationsWorkspace with a report", () => {
  it("offers the case summary and the status update, which names no option", async () => {
    completeness();
    runCopilotMock("lm", ANGELA_CASE_ID, 0);
    earlierDraft("borrower_status_update");
    const { container } = renderScreen();
    expect(await screen.findByRole("button", { name: "Draft: Internal case summary" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Open Borrower status update" }));
    await screen.findByTestId("draft");
    expect(sectionOf("status").getByText("Your request for mortgage assistance is under review.")).toBeInTheDocument();
    expect(screen.getByTestId("draft").textContent).not.toMatch(/forbearance|modification|short sale|investor/i);
    expect(container.textContent).not.toMatch(BLOCKED);
  });
});

describe("CommunicationsWorkspace with a timing hold", () => {
  it("holds the status update's release until its timing hold is overridden", async () => {
    await api.recordCaseEvent(ANGELA_CASE_ID, { kind: "application_received", event_date: "2026-10-14" });
    runCopilotMock("lm", ANGELA_CASE_ID, 0);
    const found = earlierDraft("borrower_status_update");
    await api.reviewDraft(ANGELA_CASE_ID, found.id, 1);
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Open Borrower status update" }));

    expect(await screen.findByTestId("hold-notice")).toHaveTextContent("Release of: Borrower status update is on hold");
    expect(screen.getByRole("button", { name: "Record release" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Override hold" }));
    fireEvent.change(screen.getByLabelText("Reason (required)"), { target: { value: "Sent by post." } });
    fireEvent.click(screen.getByRole("button", { name: "Save override" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "Record release" })).toBeEnabled());
    expect(screen.queryByTestId("hold-notice")).not.toBeInTheDocument();
  });
});
