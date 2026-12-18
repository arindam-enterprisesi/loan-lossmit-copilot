import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import CasesPage from "./page";

vi.mock("@/lib/server-api", () => ({
  loadCases: async () => [{ id: "abc", case_ref: "LP-0001", title: "Daniel Reyes — purchase", profile: null }],
  loadDocuments: async () => [],
}));

describe("the underwriting cases table", () => {
  it("opens a case's file from its row", async () => {
    render(await CasesPage({ params: Promise.resolve({ pillar: "underwriting" }) }));

    expect(screen.getByRole("link", { name: "Daniel Reyes — purchase" })).toHaveAttribute("href", "/files/abc");
  });
});
