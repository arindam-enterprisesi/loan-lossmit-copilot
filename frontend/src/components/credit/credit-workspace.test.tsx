import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ANGELA_CASE_ID, DANIEL_CASE_ID, mockCases } from "@/mocks/data";
import { getJobMock, JOB_QUEUE_MS, JOB_RUN_MS, resetMockStore, runCreditMock } from "@/mocks/store";
import { CreditWorkspace } from "./credit-workspace";

beforeEach(() => resetMockStore());

const daniel = mockCases.filter((c) => c.id === DANIEL_CASE_ID);

/** An analysis that already finished, as if someone ran it earlier. */
const finishEarlierRun = () => {
  const job = runCreditMock(DANIEL_CASE_ID, 0);
  getJobMock(job.id, JOB_QUEUE_MS + JOB_RUN_MS);
};

const renderScreen = (cases = daniel) => render(<CreditWorkspace cases={cases} pillarSlug="underwriting" />);
const figure = (id: string) => within(screen.getByTestId(`figure-${id}`));
const row = (name: RegExp) => within(screen.getByRole("row", { name }));

describe("CreditWorkspace before a run", () => {
  it("says nothing has been run and offers Run", async () => {
    renderScreen();
    expect(await screen.findByText(/No credit analysis yet for Daniel Reyes — purchase/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run analysis" })).toBeEnabled();
    expect(screen.queryByTestId("figure-representative")).not.toBeInTheDocument();
  });
});

describe("CreditWorkspace with an earlier result", () => {
  beforeEach(() => finishEarlierRun());

  it("says what it is: a simulated sample with illustrative settings, and that it makes no credit decision", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    expect(screen.getByText("Sample credit report (simulated). No credit bureau was contacted.")).toBeInTheDocument();
    expect(screen.getByText("Illustrative settings")).toBeInTheDocument();
    expect(screen.getByText(/It makes no credit decision/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run again" })).toBeEnabled();
  });

  it("shows the representative score, 705, beside all three bureau scores, with the method", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    expect(figure("representative").getByText("705")).toBeInTheDocument();
    expect(figure("representative").getByText(/Middle of three scores, the lower of two · Bureau C/)).toBeInTheDocument();
    expect(within(screen.getByTestId("score-Bureau A")).getByText("712")).toBeInTheDocument();
    expect(within(screen.getByTestId("score-Bureau B")).getByText("698")).toBeInTheDocument();
    expect(within(screen.getByTestId("score-Bureau C")).getByText("Representative")).toBeInTheDocument();
    expect(within(screen.getByTestId("score-Bureau A")).queryByText("Representative")).not.toBeInTheDocument();
  });

  it("shows the working behind the representative score", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    fireEvent.click(screen.getByRole("button", { name: "Show working for Representative score" }));
    expect(await screen.findByText(/Bureau A 712, Bureau B 698, Bureau C 705/)).toBeInTheDocument();
    expect(screen.getByText("Scores 712, 698, 705: the middle of the scores is 705")).toBeInTheDocument();
  });

  it("shows the total revolving utilization, 28.00%, and the monthly payments, 693.00 in all", async () => {
    renderScreen();
    await screen.findByTestId("figure-total_utilization");
    expect(figure("total_utilization").getByText("28.00%")).toBeInTheDocument();
    expect(within(screen.getByTestId("payment-monthly_payments_total")).getByText("693.00")).toBeInTheDocument();
    expect(within(screen.getByTestId("payment-monthly_payments_revolving")).getByText("163.00")).toBeInTheDocument();
    expect(within(screen.getByTestId("payment-monthly_payments_installment")).getByText("530.00")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show working for Monthly payments: All accounts" }));
    expect(await screen.findByText(/88\.00 \+ 40\.00 \+ 35\.00 \+ 420\.00 \+ 110\.00/)).toBeInTheDocument();
  });

  it("shows Northgate Card above the review level, with a bar at its 36.75% and its working", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    const northgate = row(/Northgate Card/);
    expect(northgate.getByText("36.75%")).toBeInTheDocument();
    expect(northgate.getByText("Above the review level")).toBeInTheDocument();
    expect(northgate.getByRole("meter", { name: "Northgate Card utilization" })).toHaveAttribute("aria-valuenow", "36.75");
    expect(northgate.getByText("2,940.00")).toBeInTheDocument();
    expect(northgate.getByText("of 8,000.00")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show working for Utilization of Northgate Card" }));
    // The flag on the same account quotes the same working, so look inside the drawer.
    const drawer = within(await screen.findByRole("dialog"));
    expect(drawer.getByText(/2,940\.00 \/ 8,000\.00/)).toBeInTheDocument();
    expect(drawer.getByText("Balance / credit limit")).toBeInTheDocument();
  });

  it("shows the one late payment on Northgate Card, 19 months before the report, within the lookback", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    const northgate = row(/Northgate Card/);
    expect(northgate.getByText("1 × 30-day")).toBeInTheDocument();
    expect(northgate.getByText(/Last late 5 Mar 2025, 19 months before the report/)).toBeInTheDocument();
    expect(northgate.getByText("Within the lookback")).toBeInTheDocument();
  });

  it("shows accounts that are fine without a flag, and installment accounts without a bar", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    const cardinal = row(/Cardinal Rewards Visa/);
    expect(cardinal.getByText("20.67%")).toBeInTheDocument();
    expect(cardinal.queryByText("Above the review level")).not.toBeInTheDocument();
    expect(cardinal.getByText("None")).toBeInTheDocument();
    const auto = row(/Lakeshore Auto Finance/);
    expect(auto.queryByRole("meter")).not.toBeInTheDocument();
    expect(auto.getByText("14,860.00")).toBeInTheDocument();
    expect(auto.getByText("420.00")).toBeInTheDocument();
    expect(row(/^Harbor Retail Card/).getByText("Remarks: new account")).toBeInTheDocument();
  });

  it("shows each inquiry with its matched new account, or says no new account was found", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    expect(row(/Harbor Retail\s+8 Sept 2026/).getByText("Matched: Harbor Retail Card")).toBeInTheDocument();
    expect(row(/Orion Mortgage/).getByText("No new account found")).toBeInTheDocument();
    expect(row(/Orion Mortgage/).getByText("Within the window")).toBeInTheDocument();
  });

  it("shows the template summary and the flags, each with its report line as text (the demo has no report document)", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    expect(screen.getByText("One 30-day late payment on Northgate Card, 19 months before the report date.")).toBeInTheDocument();
    expect(screen.getByText("The Orion Mortgage inquiry has no matching account.")).toBeInTheDocument();
    for (const code of ["CR-W101", "CR-W102", "CR-I102", "CR-W103"]) expect(screen.getByTestId(`flag-${code}`)).toBeInTheDocument();
    expect(within(screen.getByTestId("flag-CR-W103")).getByText(/line p1-L33/)).toBeInTheDocument();
    expect(within(screen.getByTestId("flag-CR-W103")).queryByRole("link")).not.toBeInTheDocument();
  });

  it("has no alerts and no derogatory items for Daniel, so it says so", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    expect(screen.queryByRole("heading", { name: "Alerts on the report" })).not.toBeInTheDocument();
    expect(screen.getByText("None found on the report.")).toBeInTheDocument();
  });

  it("never says approve, deny, eligible, qualifies or offer", async () => {
    renderScreen();
    await screen.findByTestId("figure-representative");
    fireEvent.click(screen.getByRole("button", { name: "Show working for Representative score" }));
    await screen.findByText(/Bureau A 712, Bureau B 698, Bureau C 705/);
    expect(document.body.textContent).not.toMatch(/approv|den(y|ied)|eligib|qualif|offer/i);
  });
});

describe("CreditWorkspace running the analysis", () => {
  it("shows progress with the stage, then the scores", async () => {
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Run analysis" }));
    expect(await screen.findByRole("progressbar")).toBeInTheDocument();
    expect(screen.getByText(/Credit report analysis: /)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run analysis" })).toBeDisabled();
    expect(screen.queryByTestId("figure-representative")).not.toBeInTheDocument();

    // The mock job takes about 4 seconds on the real clock.
    expect(await screen.findByTestId("figure-representative", {}, { timeout: 8000 })).toBeInTheDocument();
    expect(figure("representative").getByText("705")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run again" })).toBeEnabled();
  }, 15000);

  it("a case with no credit report says so when run, and Run stays available", async () => {
    renderScreen(mockCases);
    await screen.findByText(/No credit analysis yet/);
    fireEvent.change(screen.getByLabelText("Case"), { target: { value: ANGELA_CASE_ID } });
    fireEvent.click(await screen.findByRole("button", { name: "Run analysis" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This case has no credit report to analyse");
    await waitFor(() => expect(screen.getByRole("button", { name: "Run analysis" })).toBeEnabled());
  });
});
