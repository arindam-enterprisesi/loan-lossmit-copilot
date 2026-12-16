import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CaseRow } from "@/lib/lending";
import { matchesSearch, QueueScreen } from "./queue-screen";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/personal-banking/cases",
  useSearchParams: () => new URLSearchParams(),
}));

const row = (id: string, ref: string, name: string, lane: string, status = "with_our_team"): CaseRow => ({
  id,
  case_ref: ref,
  title: `${name} — Personal loan`,
  pillar: "underwriting",
  product: "personal_loan",
  kind: "personal_loan",
  currency: "BBD",
  source: "borrower",
  status,
  status_label: status === "outcome_recorded" ? "Outcome recorded" : "With our team",
  borrower_names: name ? [name] : [],
  last_activity_at: "2026-12-09T10:00:00Z",
  lane,
  open_flags: 8,
});

const items = [
  row("c1", "PL-0001", "Marcus Alleyne", "no_exceptions_found"),
  row("c2", "PL-0002", "Shanelle Greenidge", "exceptions_to_review"),
  row("c3", "PL-0003", "Trevor Boyce", "outside_policy"),
];

afterEach(() => vi.unstubAllGlobals());

const show = async (rows: CaseRow[] = items) => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: rows }))));
  render(<QueueScreen />);
  return screen.findByRole("searchbox", { name: "Search cases by borrower name" });
};

describe("matchesSearch", () => {
  it("ignores case and surrounding spaces, and matches the case reference too", () => {
    expect(matchesSearch(items[1], "  shanelle ")).toBe(true);
    expect(matchesSearch(items[1], "GREENIDGE")).toBe(true);
    expect(matchesSearch(items[1], "pl-0002")).toBe(true);
    expect(matchesSearch(items[1], "marcus")).toBe(false);
  });

  it("falls back to the title when a case has no borrower name, as the table does", () => {
    expect(matchesSearch(row("c4", "PL-0004", "", "outside_policy"), "personal loan")).toBe(true);
  });

  it("matches everything when the box is empty", () => {
    expect(matchesSearch(items[0], "")).toBe(true);
    expect(matchesSearch(items[0], "   ")).toBe(true);
  });
});

describe("cases page search", () => {
  it("shows every case until something is typed", async () => {
    await show();
    expect(screen.getByText("Marcus Alleyne")).toBeInTheDocument();
    expect(screen.getByText("Shanelle Greenidge")).toBeInTheDocument();
    expect(screen.getByText("Trevor Boyce")).toBeInTheDocument();
  });

  it("narrows the list and the group counts to the borrower typed, then restores it", async () => {
    const box = await show();
    fireEvent.change(box, { target: { value: "shanelle" } });
    expect(screen.getByText("Shanelle Greenidge")).toBeInTheDocument();
    expect(screen.queryByText("Marcus Alleyne")).not.toBeInTheDocument();
    expect(screen.queryByText("Trevor Boyce")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Outside policy/ })).not.toBeInTheDocument();
    expect(screen.getByText("Exceptions to review (1)")).toBeInTheDocument();
    fireEvent.change(box, { target: { value: "" } });
    expect(screen.getByText("Marcus Alleyne")).toBeInTheDocument();
    expect(screen.getByText("Trevor Boyce")).toBeInTheDocument();
  });

  it("says so when no case matches, and keeps the search box so it can be cleared", async () => {
    const box = await show();
    fireEvent.change(box, { target: { value: "nobody" } });
    expect(screen.getByText("No cases match “nobody”.")).toBeInTheDocument();
    expect(box).toBeInTheDocument();
    expect(screen.queryByText("Marcus Alleyne")).not.toBeInTheDocument();
  });

  it("searches finished cases too", async () => {
    const box = await show([...items, row("c5", "PL-0005", "Ann Clarke", "no_exceptions_found", "outcome_recorded")]);
    fireEvent.change(box, { target: { value: "clarke" } });
    expect(screen.getByText("Ann Clarke")).toBeInTheDocument();
    expect(screen.getByText("Outcome recorded (1)")).toBeInTheDocument();
  });

  it("shows no search box, only the empty message, when there are no applications", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [] }))));
    render(<QueueScreen />);
    expect(await screen.findByText(/No applications yet/)).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
  });
});
