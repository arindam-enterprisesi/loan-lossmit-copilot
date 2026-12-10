import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SAMPLES } from "@/components/a2ui/samples";

const api = vi.hoisted(() => ({
  conversations: vi.fn().mockResolvedValue({ items: [] }),
  conversation: vi.fn(),
  ask: vi.fn(),
}));
vi.mock("@/lib/lending", () => ({ chatApi: api }));

import { ChatScreen } from "./chat-screen";

describe("ChatScreen", () => {
  it("shows a case as a link and a policy rule as its own text", async () => {
    api.ask.mockResolvedValue({
      conversation_id: "c1",
      answer: {
        role: "assistant",
        content: "PL-0001 is waiting. The standard rate is 8.75% [RS-02].",
        at: "2026-12-07T10:00:00Z",
        citations: [
          { type: "case", id: "abc", case_ref: "PL-0001" },
          { type: "policy", id: "RS-02", title: "rate standard", source: "Barbados rate sheet, illustrative", lines: ["rate standard: 8.75%"] },
        ],
      },
    });
    render(<ChatScreen />);
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Rate?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByRole("link", { name: "PL-0001" })).toHaveAttribute("href", "/personal-banking/cases/abc");
    expect(screen.getByText("RS-02")).toBeInTheDocument();
    expect(screen.getByText("rate standard: 8.75%")).toBeInTheDocument();
    expect(screen.getByText("Barbados rate sheet, illustrative")).toBeInTheDocument();
  });
});

describe("ChatScreen answer cards", () => {
  const answer = (over: object) => ({
    conversation_id: "c1",
    answer: { role: "assistant", content: "Here you are.", at: "2026-12-09T10:00:00Z", citations: [], ...over },
  });

  it("draws the card that came with an answer, and a button on it asks the follow-up", async () => {
    api.ask.mockReset();
    api.ask
      .mockResolvedValueOnce(answer({ content: "Three files are listed.", surfaces: SAMPLES.find((s) => s.title === "Listing cases")!.messages }))
      .mockResolvedValueOnce(answer({ content: "PL-0001 is with our team." }));
    render(<ChatScreen />);
    fireEvent.click(screen.getByRole("button", { name: "Which personal loan files have exceptions to review?" }));

    expect(await screen.findByTestId("a2ui-surface")).toHaveAttribute("data-kind", "list");
    fireEvent.click(screen.getAllByRole("button", { name: "Summarise" })[0]);

    expect(await screen.findByText("PL-0001 is with our team.")).toBeInTheDocument();
    expect(api.ask).toHaveBeenLastCalledWith("Summarise PL-0001.", "c1");
  });

  it("asks the question a filter form on a card makes up from its choices", async () => {
    api.ask.mockReset();
    api.ask
      .mockResolvedValueOnce(answer({ content: "Three files are listed.", surfaces: SAMPLES.find((s) => s.title === "Cases, a chart and a filter")!.messages }))
      .mockResolvedValueOnce(answer({ content: "One file needs more information." }));
    render(<ChatScreen />);
    fireEvent.click(screen.getByRole("button", { name: "Which personal loan files have exceptions to review?" }));

    fireEvent.change(await screen.findByLabelText("Status"), { target: { value: "More information needed" } });
    fireEvent.click(screen.getByRole("button", { name: "Show these cases" }));

    expect(await screen.findByText("One file needs more information.")).toBeInTheDocument();
    expect(api.ask).toHaveBeenLastCalledWith("Show the cases with the status More information needed.", "c1");
  });

  it("keeps the words and the case links when a card is not valid", async () => {
    api.ask.mockReset();
    api.ask.mockResolvedValueOnce(
      answer({
        content: "PL-0001 is waiting.",
        citations: [{ type: "case", id: "abc", case_ref: "PL-0001" }],
        surfaces: [{ version: "1.0", createSurface: { surfaceId: "x", components: [] } }],
      }),
    );
    render(<ChatScreen />);
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Where is it?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("PL-0001 is waiting.")).toBeInTheDocument();
    expect(screen.queryByTestId("a2ui-surface")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "PL-0001" })).toBeInTheDocument();
  });

  it("does not repeat the policy rules as chips when a policy card shows them", async () => {
    const policy = SAMPLES.find((s) => s.title === "A policy rule")!;
    api.ask.mockReset();
    api.ask.mockResolvedValueOnce(
      answer({
        content: "The target is 30% [BB-07].",
        surfaces: policy.messages,
        citations: [{ type: "policy", id: "BB-07", title: "debt service ratio", source: "Barbados addendum, illustrative", lines: ["x"] }],
      }),
    );
    render(<ChatScreen />);
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Target?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByTestId("a2ui-surface")).toHaveAttribute("data-kind", "policy");
    expect(screen.getAllByText("BB-07")).toHaveLength(1); // on the card only
  });

  it("offers the sample cards, which need no model", () => {
    render(<ChatScreen />);
    expect(screen.getByRole("link", { name: /sample answer cards/i })).toHaveAttribute("href", "/assistant/cards");
  });
});
