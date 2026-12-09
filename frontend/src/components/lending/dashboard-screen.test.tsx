import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DashboardScreen } from "./dashboard-screen";

const dashboard = {
  cards: [
    {
      key: "personal_loan",
      label: "Personal Banking: personal loans",
      currency: "BBD",
      total: 3,
      needing_attention: 2,
      by_status: { "With our team": 2, Open: 1 },
      oldest_waiting: { id: "c1", case_ref: "PL-0001", days: 1 },
    },
  ],
  personal_banking: { lanes: {}, outcomes: {}, portfolio: { debt_ratio_spread: [], limits: [] } },
  recent: [],
};

afterEach(() => vi.unstubAllGlobals());

describe("home dashboard", () => {
  it("labels each headline figure and counts one day in the singular", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(dashboard))));
    render(<DashboardScreen />);
    expect((await screen.findByText("Cases")).nextElementSibling).toHaveTextContent("3");
    expect(screen.getByText("Waiting on us").nextElementSibling).toHaveTextContent("2");
    expect(document.body.textContent).toContain("(1 day)");
  });
});
