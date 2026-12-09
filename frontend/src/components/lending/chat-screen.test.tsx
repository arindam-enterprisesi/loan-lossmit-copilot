import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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
