import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, isEditConflict } from "@/lib/api-error";
import type { Review } from "@/lib/copilot-types";
import { returnReview, reviewOf, signOff, startRun } from "@/mocks/copilot";
import { ANGELA_CASE_ID } from "@/mocks/data";
import { ReviewPanel } from "./review-panel";

const BLOCKED = /\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b/i;
const NOW = Date.now();

const record = { stage: "first", outcome: "reviewed", by: "first.person", at: "2026-10-16T10:00:00Z", note: null, current: true } as const;
const waiting: Review = {
  state: "awaiting_second",
  second_required: true,
  reasons: ["A rule condition was overridden."],
  records: [record],
};

describe("ReviewPanel", () => {
  it("is not there when no second review is needed", () => {
    const { container } = render(
      <ReviewPanel review={{ state: "reviewed", second_required: false, reasons: [], records: [record] }} onReturn={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("says why, what was recorded, and that it is not a decision", () => {
    const { container } = render(<ReviewPanel review={waiting} onReturn={vi.fn()} />);
    expect(screen.getByText("Waiting for a second reviewer")).toBeInTheDocument();
    expect(screen.getByText("A rule condition was overridden.")).toBeInTheDocument();
    expect(screen.getByText("Records a review. Not a decision.")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Review records" })).toHaveTextContent("First review · first.person");
    expect(container.textContent).not.toMatch(BLOCKED);
  });

  it("returns the report only with a reason, and keeps the dialog open on a refusal", async () => {
    const onReturn = vi.fn().mockRejectedValue(new ApiError(409, "The second review must be recorded by a different person."));
    render(<ReviewPanel review={waiting} onReturn={onReturn} />);
    fireEvent.click(screen.getByRole("button", { name: "Return with a reason" }));
    const dialog = screen.getByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Return report" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: " Check the override. " } });
    fireEvent.click(confirm);
    await waitFor(() => expect(onReturn).toHaveBeenCalledWith("Check the override.", ""));
    expect(await within(dialog).findByText("The second review must be recorded by a different person.")).toBeInTheDocument();
  });

  it("shows a return with its reason and offers no second return", () => {
    const returned = { ...record, stage: "second", outcome: "returned", by: "second.person", note: "Check the override." } as const;
    render(<ReviewPanel review={{ ...waiting, state: "returned", records: [record, returned] }} onReturn={vi.fn()} />);
    expect(screen.getByText("Returned to the first reviewer")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Review records" })).toHaveTextContent("Check the override.");
    expect(screen.queryByRole("button", { name: "Return with a reason" })).not.toBeInTheDocument();
  });
});

describe("the mock's second review", () => {
  it("waits for another person once a condition was overridden", () => {
    const run = startRun("lm", ANGELA_CASE_ID, 0, false);
    run.options[0].overridden = true;

    expect(signOff(run, undefined, NOW).report_status).toBe("in_review");
    expect(reviewOf(run).state).toBe("awaiting_second");
    expect(() => signOff(run, undefined, NOW)).toThrow("different person");
    expect(() => returnReview(run, "Check it.", NOW)).toThrow("different person");
  });
});

describe("a locked action on the field review", () => {
  it("is not read as someone else having changed the value", () => {
    expect(isEditConflict(new ApiError(409, "Outstanding.", "second_review_in_progress"))).toBe(false);
    expect(isEditConflict(new ApiError(409, "Changed.", "edit_conflict"))).toBe(true);
  });
});
