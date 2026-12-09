import { fireEvent, render, screen } from "@testing-library/react";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  proposals: vi.fn(),
  proposal: vi.fn(),
  review: vi.fn(),
  policy: vi.fn(),
  runBacktest: vi.fn(),
}));
vi.mock("@/lib/policy-lab", async (original) => ({ ...(await original<typeof import("@/lib/policy-lab")>()), policyLab: api }));

import { ChallengersTab } from "./challengers-tab";
import { ReviewsTab } from "./reviews-tab";

const WORDS = /approv|deny|denied|denial|eligib|qualif|\boffer/i;

const summary = { id: "p1", code: "CP-0001", title: "Raise the line", state: "submitted", origin: "manual", at: "2026-12-08T10:00:00Z", author: "A", reviewer: null, review_note: null, out_of_date: false };
const proposal = {
  ...summary,
  changes: [{ parameter_id: "POL-DSR-EXCEPTION", name: "debt service ratio exception above", from: "0.40", to: "0.42", from_shown: "40.00%", to_shown: "42.00%", class: "exception_based", regional: true, reprices: false }],
  rationale: "",
  reports: [],
  report_is_current: true,
  may_review: true,
  history: [],
};

describe("ReviewsTab", () => {
  it("needs a note, and records the second person's review", async () => {
    api.proposals.mockResolvedValue({ items: [summary] });
    api.proposal.mockResolvedValue(proposal);
    api.review.mockResolvedValue({ ...proposal, state: "accepted", may_review: false });
    const { container } = render(<ReviewsTab proposalId="p1" onSelect={vi.fn()} datasetId={null} />);

    const accept = await screen.findByRole("button", { name: "Accept change" });
    expect(accept).toBeDisabled();
    expect(screen.getByRole("button", { name: "Do not accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Return for revision" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Review note"), { target: { value: "Looked at the guards." } });
    fireEvent.click(accept);

    expect(api.review).toHaveBeenCalledWith("p1", "accept", "Looked at the guards.", []);
    expect(container.textContent).not.toMatch(WORDS);
  });

  it("cannot accept a change that does not meet a portfolio limit", async () => {
    api.proposals.mockResolvedValue({ items: [summary] });
    api.proposal.mockResolvedValue({
      ...proposal,
      guard_review: { blocking: [{ id: "G-HIGH-RATIO", title: "Above today's line", words: "Guard broken" }], to_acknowledge: [], needs_evidence: false },
    });
    render(<ReviewsTab proposalId="p1" onSelect={vi.fn()} datasetId={null} />);

    const accept = await screen.findByRole("button", { name: "Accept change" });
    fireEvent.change(screen.getByLabelText("Review note"), { target: { value: "Seen." } });
    expect(accept).toBeDisabled();
    expect(screen.getByRole("button", { name: "Return for revision" })).toBeEnabled();
    expect(screen.getByRole("alert")).toHaveTextContent("cannot be accepted");
  });

  it("needs each warning ticked before accepting", async () => {
    api.proposals.mockResolvedValue({ items: [summary] });
    api.proposal.mockResolvedValue({
      ...proposal,
      guard_review: { blocking: [], to_acknowledge: [{ id: "G-BAD-RATE", title: "Estimated bad rate", words: "Guard broken" }], needs_evidence: true },
    });
    api.review.mockResolvedValue(proposal);
    render(<ReviewsTab proposalId="p1" onSelect={vi.fn()} datasetId={null} />);

    const accept = await screen.findByRole("button", { name: "Accept change" });
    fireEvent.change(screen.getByLabelText("Review note"), { target: { value: "Inside chance." } });
    expect(accept).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(accept);
    expect(api.review).toHaveBeenLastCalledWith("p1", "accept", "Inside chance.", ["G-BAD-RATE"]);
    expect(screen.getByText("Needs more evidence")).toBeInTheDocument();
  });

  it("tells the author that a second person must review", async () => {
    api.proposals.mockResolvedValue({ items: [summary] });
    api.proposal.mockResolvedValue({ ...proposal, may_review: false });
    render(<ReviewsTab proposalId="p1" onSelect={vi.fn()} datasetId={null} />);

    expect(await screen.findByText(/A second person must review this/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept change" })).not.toBeInTheDocument();
  });
});

describe("ChallengersTab", () => {
  it("lets only changeable values be chosen and warns about a regional one", async () => {
    const value = { unit: "ratio", source: "v0.9", meaning: "", regional: true, reprices: false, used: true, rule_id: "R-DSR" };
    api.policy.mockResolvedValue({
      parameters: [
        { ...value, id: "POL-DSR-EXCEPTION", key: "dsr_exception_above", value: "0.40", shown: "40.00%", class: "exception_based", changeable: true },
        { ...value, id: "POL-DSR-MAX", key: "dsr_prohibited_above", value: "0.45", shown: "45.00%", class: "mandatory", changeable: false },
      ],
    });
    render(
      <ChallengersTab drafts={[{ name: "One", changes: [{ parameter_id: "POL-DSR-EXCEPTION", value: "0.42" }] }]} setDrafts={vi.fn()} datasetId="d1" onRun={vi.fn()} onSaved={vi.fn()} />,
    );

    expect(await screen.findByLabelText("Policy value")).toHaveTextContent("POL-DSR-EXCEPTION");
    expect(screen.getByLabelText("Policy value")).not.toHaveTextContent("POL-DSR-MAX");
    expect(screen.getByText(/regional policy/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run backtest" })).toBeEnabled();
  });
});

describe("wording", () => {
  it("no policy lab screen uses decision words", () => {
    const folder = join(process.cwd(), "src/components/lending/policy-lab");
    for (const file of readdirSync(folder).filter((f) => f.endsWith(".tsx") && !f.includes(".test."))) {
      expect(readFileSync(join(folder, file), "utf-8"), file).not.toMatch(WORDS);
    }
  });
});
