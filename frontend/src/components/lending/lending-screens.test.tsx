import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApplicationScreen } from "@/components/portal/application-screen";
import type { BorrowerApplication, StaffFile } from "@/lib/lending";
import { figureText, Rules } from "./file/assessment";
import { Outcomes } from "./file/records";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }));

const BANNED = /approv|deny|denied|denial|eligib|qualif|\boffer/i;

const application: BorrowerApplication = {
  id: "c1",
  case_ref: "PL-0001",
  kind: "personal_loan",
  label: "Personal loan (Barbados)",
  currency: "BBD",
  status: "waiting_for_response",
  status_label: "Waiting for your response",
  amount: "15000.00",
  term_months: 60,
  purpose: "vehicle",
  answers: {},
  consents_given: ["data_processing", "credit_bureau"],
  documents: [{ id: "d1", file_name: "payslip.pdf", type: "pay_stub", status_label: "Received" }],
  still_needed: [{ key: "payslips", label: "Recent payslips", types: ["pay_stub"], provided: true }],
  missing_to_submit: [],
  request: null,
  messages: [],
  letters: [],
  revised_terms: {
    requested: { amount: "15000.00", term_months: 60 },
    revised: { amount: "5000.00", term_months: 48, annual_rate: "8.75", instalment: "123.84", total_repayable: "5944.32" },
    note: "Accepting these terms does not mean the loan will go ahead.",
  },
};

afterEach(() => vi.unstubAllGlobals());

describe("borrower application", () => {
  it("shows revised terms beside the request and sends the answer", async () => {
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      const body = url.endsWith("/options") ? { products: {}, consents: [] } : application;
      return new Response(JSON.stringify(body), { status: init?.method === "POST" ? 200 : 200 });
    });
    vi.stubGlobal("fetch", fetch);
    render(<ApplicationScreen caseId="c1" />);
    expect(await screen.findByText("5,000.00")).toBeInTheDocument();
    expect(screen.getByText("Waiting for your response")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(BANNED);
    fireEvent.click(screen.getByRole("button", { name: "Accept these terms" }));
    await waitFor(() => {
      const sent = fetch.mock.calls.find(([url]) => url.endsWith("/revised-terms"));
      expect(sent?.[1]?.body).toBe(JSON.stringify({ accept: true }));
    });
  });
});

describe("case page", () => {
  it("shows a ratio as a percent without recalculating it", () => {
    expect(figureText({ name: "r", value: "0.3625", unit: "ratio", working: "" })).toBe("36.25%");
    expect(figureText({ name: "r", value: "0.05", unit: "ratio", working: "" })).toBe("5.00%");
    expect(figureText({ name: "r", value: "1.2", unit: "ratio", working: "" })).toBe("120.00%");
    expect(figureText({ name: "m", value: "15000.00", unit: "bbd", working: "" })).toBe("15,000.00");
  });

  it("shows the policy text behind a clause, marked as a quote", () => {
    const passages = [
      { ref: "v0.9 s9.3", source: "Credit policy v0.9", heading: "9.3 Personal loans", lines: ["Seven years."], quoted: true, withheld: 1 },
      { ref: "BB-04", source: "Barbados addendum", heading: "BB-04", lines: ["term min months: 12"], quoted: false, withheld: 0 },
    ];
    render(<Rules rules={[{ rule_id: "R-TERM-MAX", title: "Longest term", status: "within", detail: "", clause: "v0.9 s9.3, BB-04", passages }]} />);
    expect(screen.getByText("Seven years.").closest("blockquote")).not.toBeNull();
    expect(screen.getByText("term min months: 12").closest("blockquote")).toBeNull();
    expect(screen.getByText(/Quoted from the/)).toBeInTheDocument();
    expect(screen.getByText(/1 line\(s\) not shown/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("will not record an outcome that is blocked, and says why", () => {
    const file = {
      case: { status: "with_our_team" },
      outcomes: [],
      outcome_blockers: { proceed: ["Sign off the current memo first."] },
    } as unknown as StaffFile;
    render(<Outcomes file={file} act={vi.fn()} busy={false} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Outcome" }), { target: { value: "proceed" } });
    fireEvent.change(screen.getByLabelText("Your reasons"), { target: { value: "Reviewed." } });
    expect(screen.getByRole("button", { name: "Record" })).toBeDisabled();
    expect(screen.getByText("Sign off the current memo first.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(BANNED);
  });
});
