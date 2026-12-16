import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApplicationScreen } from "@/components/portal/application-screen";
import type { BorrowerApplication, StaffFile } from "@/lib/lending";
import { figureText, Rules } from "./file/assessment";
import { Copilot } from "./file/copilot";
import { Outcomes } from "./file/records";
import { Declared } from "./file/declared";
import { DebtsPaidOff, Points } from "./file/review";
import { Checks } from "./file/underwriting";
import { PortalHome } from "@/components/portal/portal-home";
import { casePath } from "./pb-nav";
import { StaffSidebar } from "./staff-sidebar";

const location = { path: "/", query: "" };
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => location.path,
  useSearchParams: () => new URLSearchParams(location.query),
}));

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
  documents: [{ id: "d1", file_name: "payslip.pdf", type: "pay_stub", status_label: "Received", state: "accepted", message: "Received." }],
  warnings: [],
  still_needed: [{ key: "payslips", label: "Recent payslips", types: ["pay_stub"], provided: true }],
  missing_to_submit: [],
  request: null,
  messages: [],
  letters: [],
  revised_terms: {
    requested: { amount: "15000.00", term_months: 60 },
    revised: { amount: "5000.00", term_months: 48, annual_rate: "8.75", instalment: "123.84", total_repayable: "5944.32" },
    note: "Accepting these terms does not mean the loan will go ahead.",
    answer_by: "2026-12-21",
  },
  can_withdraw: true,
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

  it("shows the last day to answer and withdraws only after a second click", async () => {
    const fetch = vi.fn(
      async (url: string) => new Response(JSON.stringify(url.endsWith("/options") ? { products: {}, consents: [] } : application), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetch);
    render(<ApplicationScreen caseId="c1" />);
    expect(await screen.findByText(/Please answer by 2026-12-21/)).toBeInTheDocument();
    const sent = () => fetch.mock.calls.some(([url]) => url.endsWith("/withdraw"));
    fireEvent.click(screen.getByRole("button", { name: "Withdraw application" }));
    expect(sent()).toBe(false);
    expect(document.body.textContent).not.toMatch(BANNED);
    fireEvent.click(screen.getByRole("button", { name: "Yes, withdraw it" }));
    await waitFor(() => expect(sent()).toBe(true));
  });

  it("names an old document, waits for a tick before sending, and lets a file be named", async () => {
    const draft: BorrowerApplication = {
      ...application,
      status: "draft",
      status_label: "Draft",
      revised_terms: null,
      documents: [{ id: "d2", file_name: "scan.pdf", type: null, status_label: "Received", state: "type_needed", message: "We could not tell what this is. Please choose what it is." }],
      warnings: [{ key: "payslip_max_age_days", message: "Your newest payslip is dated 1 May 2026. Please send one from the last 45 days." }],
    };
    const fetch = vi.fn(
      async (url: string) => new Response(JSON.stringify(url.endsWith("/options") ? { products: {}, consents: [] } : draft), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetch);
    render(<ApplicationScreen caseId="c1" />);
    expect(await screen.findByText(/dated 1 May 2026/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
    expect(document.body.textContent).not.toMatch(BANNED);

    fireEvent.change(screen.getByLabelText("What is scan.pdf?"), { target: { value: "pay_stub" } });
    await waitFor(() => {
      const sent = fetch.mock.calls.find(([url]) => url.endsWith("/documents/d2/type"));
      expect(sent).toBeDefined();
    });

    fireEvent.click(screen.getByLabelText("Send anyway; the team will check."));
    await waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => {
      const sent = fetch.mock.calls.find(([url]) => url.endsWith("/submit")) as [string, RequestInit] | undefined;
      expect(sent?.[1]?.body).toBe(JSON.stringify({ send_anyway: true }));
    });
  });

  it("says why a second application of the same kind cannot be started", async () => {
    const message = "You already have one of these open (PL-0001). Continue that one.";
    const fetch = vi.fn(async (_url: string, init?: RequestInit) =>
      init?.method === "POST"
        ? new Response(JSON.stringify({ code: "already_open", message }), { status: 409 })
        : new Response(JSON.stringify({ items: [] }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetch);
    render(<PortalHome />);
    await screen.findByText("You have not started anything yet.");
    fireEvent.click(screen.getAllByRole("button", { name: "Start" })[0]);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });
});

describe("what a person records before Proceed", () => {
  const file = (extra: object) =>
    ({
      case: { status: "with_our_team", product: "personal_loan", currency: "BBD" },
      application: { submitted_at: "2026-12-07T09:00:00Z", amount: "15000.00", term_months: 48, purpose: "debt_consolidation", answers: { monthly_other_income: "500.00" } },
      checks: [],
      points: [],
      debts: [],
      corrections: [],
      ...extra,
    }) as unknown as StaffFile;

  it("notes a point that was looked at", () => {
    const act = vi.fn(async () => true);
    const points = [{ key: "rule:R-DSR", title: "Debt service ratio", subject: "35.27%", looked_at: null }];
    render(<Points file={file({ points })} act={act} busy={false} />);
    expect(screen.getByRole("button", { name: "Save note" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("What you saw: Debt service ratio"), { target: { value: "Checked." } });
    fireEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(act).toHaveBeenCalledWith("points", { key: "rule:R-DSR", note: "Checked." });
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("marks a debt the loan pays off, with a note", () => {
    const act = vi.fn(async () => true);
    const debts = [{ key: "debt:bureau:1", label: "Personal loan", monthly_payment: "900.00", balance: "9500.00", paid_off: false, note: null }];
    render(<DebtsPaidOff file={file({ debts })} act={act} busy={false} />);
    expect(screen.getByText(/9,500.00/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Note for Personal loan"), { target: { value: "Settlement letter." } });
    fireEvent.click(screen.getByRole("button", { name: "Mark as paid off" }));
    expect(act).toHaveBeenCalledWith("debts", { key: "debt:bureau:1", paid_off: true, note: "Settlement letter." });
  });

  it("sends one corrected answer with its reason and shows the history", () => {
    const act = vi.fn(async () => true);
    const corrections = [{ by: "Admin", at: "2026-12-07T10:00:00Z", reason: "Typed on the phone.", changes: [{ field: "date_of_birth", before: "1985-02-14", after: "1986-02-14" }] }];
    render(<Declared file={file({ corrections })} act={act} busy={false} />);
    expect(screen.getByText(/1985-02-14 → 1986-02-14/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Which answer" }), { target: { value: "household_size" } });
    fireEvent.change(screen.getByLabelText("Correct value"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Why you are changing it"), { target: { value: "Confirmed by phone." } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(act).toHaveBeenCalledWith("answers", { changes: { household_size: 3 }, reason: "Confirmed by phone." });
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("needs an amount to record other income as proven", () => {
    const act = vi.fn(async () => true);
    render(<Checks file={file({})} act={act} busy={false} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Check" }), { target: { value: "other_income" } });
    fireEvent.change(screen.getByLabelText("What you did"), { target: { value: "Receipts seen." } });
    expect(screen.getByRole("button", { name: "Record" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Monthly amount proven"), { target: { value: "500.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    expect(act).toHaveBeenCalledWith("checks", { kind: "other_income", result: "clear", note: "Receipts seen.", amount: "500.00" });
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

describe("Personal Banking menu", () => {
  it("has its own entries and keeps the application in view", () => {
    location.path = "/personal-banking/cases/c9";
    render(<StaffSidebar user={null} />);
    expect(screen.getByText("Personal Banking Copilot")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Affordability and policy" })).toHaveAttribute("href", "/personal-banking/affordability?case=c9");
    expect(screen.getByRole("link", { name: "Cases" })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("link", { name: "Messages" })).toBeNull(); // messages are on the case page
    // One way back, not a second menu.
    expect(screen.getByRole("link", { name: "Home" })).toHaveAttribute("href", "/");
    expect(screen.queryByRole("link", { name: "Loss mitigation" })).toBeNull();
  });

  it("stays in view while a long page scrolls", () => {
    location.path = "/assistant";
    render(<StaffSidebar user={null} />);
    expect(screen.getByRole("navigation")).toHaveClass("sticky", "top-0", "h-screen", "overflow-y-auto");
  });

  it("leaves the general menu elsewhere", () => {
    location.path = "/assistant";
    render(<StaffSidebar user={null} />);
    expect(screen.getByText("Lending Copilot")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Affordability and policy" })).toBeNull();
  });

  it("opens a personal loan inside Personal Banking and other cases on the general page", () => {
    expect(casePath("a", "PL-0001")).toBe("/personal-banking/cases/a");
    expect(casePath("b", "LM-0001")).toBe("/files/b");
  });
});

describe("underwriting agent", () => {
  const report = {
    kind: "credit_memo",
    version: 1,
    status: "draft",
    current: true,
    sections: {
      narrative: { summary: "One point to review.", strengths: [], points_to_review: [], questions: [] },
      policy_references: [{ passage_id: "cp-v09.s9.3", source: "Credit policy, 9.3", summary: "Borrowing is limited against income." }],
      what_if_scenarios: [{ label: "a smaller amount", explanation: "The instalment would be lower.", figures: [{ ref: "what_if.1.instalment", value: "123.84", working: "5,000.00 over 48 months" }] }],
    },
    conditions: [{ id: "k1", text: "Provide card statements.", edited_text: null, reason: null, decision: "pending", priority: "attention", source: "agent", by: null, met: null }],
    agents: [{ agent: "supervisor", status: "succeeded" }],
    sign_offs: [],
  };

  it("shows what each agent produced and records the reviewer's choice on a condition", () => {
    const act = vi.fn(async () => true);
    render(<Copilot file={{ case: { status: "with_our_team" }, report, agents_job: null } as unknown as StaffFile} act={act} busy={false} />);
    expect(screen.getByText("Borrowing is limited against income.")).toBeInTheDocument();
    expect(screen.getByText("Supervisor")).toBeInTheDocument();
    expect(screen.getByText(/123.84/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(act).toHaveBeenCalledWith("memo/conditions/k1", { decision: "accepted", text: null, reason: null });
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("marks an accepted condition as met, and shows who did", () => {
    const act = vi.fn(async () => true);
    const [first] = report.conditions;
    const conditions = [
      { ...first, decision: "accepted" },
      { ...first, id: "k2", text: "Confirm the account.", decision: "accepted", met: { note: "Done by phone.", by: "Admin", at: "2026-12-07T10:00:00Z" } },
    ];
    render(<Copilot file={{ case: { status: "with_our_team" }, report: { ...report, status: "signed_off", conditions }, agents_job: null } as unknown as StaffFile} act={act} busy={false} />);
    expect(screen.getByText(/Admin, 2026-12-07/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("How it was met: Provide card statements."), { target: { value: "Statements received." } });
    fireEvent.click(screen.getByRole("button", { name: "Mark as met" }));
    expect(act).toHaveBeenCalledWith("memo/conditions/k1/met", { text: "Statements received." });
  });

  it("shows the step it is on while it runs", () => {
    const job = { status: "running", stage: "writing", progress: 0.45, error: null };
    render(<Copilot file={{ case: { status: "with_our_team" }, report: null, agents_job: job } as unknown as StaffFile} act={vi.fn()} busy={false} />);
    expect(screen.getByRole("status")).toHaveTextContent("Writing the memo");
    expect(screen.getByRole("button", { name: "Run the underwriting agent" })).toBeDisabled();
  });
});

