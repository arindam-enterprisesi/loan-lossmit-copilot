import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CATALOG_ID, type A2uiAction, type A2uiMessage } from "@/lib/a2ui";
import { SAMPLES } from "./samples";
import { SamplesScreen } from "./samples-screen";
import { A2uiMessages } from "./surface";

const sample = (title: string) => SAMPLES.find((s) => s.title === title)!;

function surface(components: Record<string, unknown>[], dataModel: Record<string, unknown> = {}, surfaceId = "s1"): A2uiMessage {
  return { version: "1.0", createSurface: { surfaceId, catalogId: CATALOG_ID, components, dataModel } } as unknown as A2uiMessage;
}

describe("A2uiMessages", () => {
  it("draws the counts as tiles", () => {
    render(<A2uiMessages messages={sample("Counting cases").messages} />);
    const card = screen.getByTestId("a2ui-surface");
    expect(card).toHaveAttribute("data-kind", "count");
    expect(within(card).getByText("Cases by copilot")).toBeInTheDocument();
    expect(within(card).getByText("Personal loan")).toBeInTheDocument();
    expect(within(card).getByText("3")).toBeInTheDocument();
    expect(within(card).getByText("Mortgage underwriting")).toBeInTheDocument();
  });

  it("fills a table from the data model and a button in a row asks a follow-up", () => {
    const onAction = vi.fn<(action: A2uiAction) => void>();
    render(<A2uiMessages messages={sample("Listing cases").messages} onAction={onAction} />);
    expect(screen.getByText("Marcus Alleyne")).toBeInTheDocument();
    expect(screen.getByText("Shanelle Greenidge")).toBeInTheDocument();
    expect(screen.getByText("Information missing", { selector: "span" })).toBeInTheDocument(); // the badge, not the filter's option

    fireEvent.click(screen.getAllByRole("button", { name: "Summarise" })[1]);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction.mock.calls[0][0]).toMatchObject({
      name: "ask_followup",
      userMessage: "Summarise PL-0002.",
      context: { caseRef: "PL-0002" },
    });
    expect(onAction.mock.calls[0][0].surfaceId).toMatch(/^s_/);
    expect(new Date(onAction.mock.calls[0][0].timestamp).toString()).not.toBe("Invalid Date");
  });

  it("links a case that has an ID to its page and shows one without as plain text", () => {
    const message = surface(
      [
        { id: "root", component: "Card", child: "t" },
        { id: "t", component: "Table", columns: [{ key: "case", label: "Case", kind: "case" }], rows: { "@path": "/rows" } },
      ],
      { rows: [{ case: { caseRef: "PL-0001", caseId: "abc" } }, { case: { caseRef: "LP-0002", caseId: "def" } }, { case: { caseRef: "PL-0009" } }] },
    );
    render(<A2uiMessages messages={[message]} />);
    expect(screen.getByRole("link", { name: "PL-0001" })).toHaveAttribute("href", "/personal-banking/cases/abc");
    expect(screen.getByRole("link", { name: "LP-0002" })).toHaveAttribute("href", "/files/def");
    expect(screen.getByText("PL-0009")).not.toHaveAttribute("href");
  });

  it("draws a case card with its sections, the important ones open", () => {
    const onAction = vi.fn<(action: A2uiAction) => void>();
    render(<A2uiMessages messages={sample("One case").messages} onAction={onAction} />);
    const card = screen.getByTestId("a2ui-surface");
    expect(within(card).getByText("12,000.00")).toBeInTheDocument();
    expect(within(card).getByText("Waiting on us")).toBeInTheDocument();
    expect(within(card).getByText("A recent payslip")).toBeInTheDocument();
    const rules = within(card).getByText("Rules not within policy (1)").closest("details")!;
    const figures = within(card).getByText("Affordability figures (2)").closest("details")!;
    expect(rules).toHaveAttribute("open");
    expect(figures).not.toHaveAttribute("open");
    expect(within(card).getByText("34.10% is above the 30.00% target.")).toBeInTheDocument();

    fireEvent.click(within(card).getByRole("button", { name: "Show documents" }));
    expect(onAction.mock.calls[0][0].userMessage).toBe("Show the documents for PL-0001.");
  });

  it("draws the documents and the policy cards", () => {
    render(<A2uiMessages messages={[...sample("A case's documents").messages, ...sample("A policy rule").messages]} />);
    expect(screen.getByText("payslip-nov.pdf")).toBeInTheDocument();
    expect(screen.getByText("Needs review")).toBeInTheDocument();
    expect(screen.getByText("Island Trading Ltd")).toBeInTheDocument();
    expect(screen.getByText("Barbados addendum, illustrative")).toBeInTheDocument();
  });

  it("follows a data update", () => {
    const messages = [
      surface([{ id: "root", component: "Card", child: "h" }, { id: "h", component: "Heading", text: { "@path": "/name" } }], { name: "Before" }),
      { version: "1.0", updateDataModel: { surfaceId: "s1", path: "/name", value: "After" } },
    ];
    render(<A2uiMessages messages={messages} />);
    expect(screen.getByText("After")).toBeInTheDocument();
    expect(screen.queryByText("Before")).not.toBeInTheDocument();
  });

  it("draws nothing for a card that fails its checks, and nothing for a button that asks for anything else", () => {
    const unknown = surface([{ id: "root", component: "Iframe", src: "https://example.com" }]);
    const bad = surface([
      { id: "root", component: "Card", child: "b" },
      { id: "l", component: "Text", text: "Delete" },
      { id: "b", component: "Button", child: "l", action: { event: { name: "delete_case", userMessage: "Delete it" } } },
    ]);
    const { container } = render(<A2uiMessages messages={[unknown, bad]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("does not fail when nobody is listening for the button", () => {
    render(<A2uiMessages messages={sample("Listing cases").messages} />);
    fireEvent.click(screen.getAllByRole("button", { name: "Summarise" })[0]);
    expect(screen.getByTestId("a2ui-surface")).toBeInTheDocument();
  });
});

describe("charts, a timeline, a flowchart and a form", () => {
  it("draws counts as a donut chart with the figures beside it, and says them in words too", async () => {
    render(<A2uiMessages messages={sample("Counts as a donut chart").messages} />);
    expect(await screen.findByRole("img", { name: "Cases by copilot: Personal loan 3, Mortgage underwriting 1" })).toBeInTheDocument();
    const card = screen.getByTestId("a2ui-surface");
    expect(card).toHaveAttribute("data-kind", "composed");
    expect(within(card).getByText("Where the waiting work is")).toBeInTheDocument();
    expect(within(card).getAllByText("Personal loan").length).toBeGreaterThan(0);
  });

  it("draws a bar chart of what the data says, and a filter form that asks a question", async () => {
    const onAction = vi.fn<(action: A2uiAction) => void>();
    render(<A2uiMessages messages={sample("Cases, a chart and a filter").messages} onAction={onAction} />);
    expect(await screen.findByRole("img", { name: /Cases by status: .*More information needed 1/ })).toBeInTheDocument();
    expect(screen.getByText("Shanelle Greenidge")).toBeInTheDocument(); // the table of the same card

    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "More information needed" } });
    fireEvent.change(screen.getByLabelText("Copilot"), { target: { value: "Personal loan" } });
    fireEvent.click(screen.getByRole("button", { name: "Show these cases" }));
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction.mock.calls[0][0]).toMatchObject({
      name: "ask_followup",
      userMessage: "Show the cases for Personal loan with the status More information needed.",
    });

    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Copilot"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Show these cases" }));
    expect(onAction.mock.calls[1][0].userMessage).toBe("Show the cases.");
  });

  it("draws a flowchart with a box per stage and a timeline with a step per change", async () => {
    render(<A2uiMessages messages={sample("Pipeline and history together").messages} />);
    expect(await screen.findByText("Hardship letter reading", { selector: ".truncate" })).toBeInTheDocument();
    expect(screen.getByText("Out of date", { selector: "div" })).toBeInTheDocument();
    expect(screen.getByText(/Waiting on a person: A person has to confirm/, { selector: "div" })).toBeInTheDocument();
    expect(screen.getByText("3 of 8 stages done")).toBeInTheDocument();
    // the timeline: the newest change first, with its date and what code recorded about it
    const steps = screen.getAllByRole("listitem").filter((li) => li.textContent?.includes("From "));
    expect(steps[0]).toHaveTextContent("2026-12-08");
    expect(steps[0]).toHaveTextContent("With our team");
    expect(steps[0]).toHaveTextContent("From Submitted · Picked up by the loss mitigation specialist · a team member");
    expect(steps[1]).toHaveTextContent("From Draft · the system");
  });

  it("draws the fixed pipeline and history cards from the same data", async () => {
    render(<A2uiMessages messages={[...sample("Where a mortgage file stands").messages, ...sample("A case's history").messages]} />);
    expect(await screen.findByText("Rules and lender view", { selector: ".truncate" })).toBeInTheDocument();
    expect(screen.getByText("Status history")).toBeInTheDocument();
    expect(screen.getAllByTestId("a2ui-surface").map((s) => s.getAttribute("data-kind"))).toEqual(["pipeline", "history"]);
  });

  it("draws a case the way the question needed: its badges, tiles, one open section and buttons", () => {
    const onAction = vi.fn<(action: A2uiAction) => void>();
    render(<A2uiMessages messages={sample("A case, shaped by the question").messages} onAction={onAction} />);
    const card = screen.getByTestId("a2ui-surface");
    expect(within(card).getByRole("heading", { name: "PL-0001" })).toBeInTheDocument();
    expect(within(card).getByText("Waiting on us")).toBeInTheDocument();
    expect(within(card).getByText("12,000.00")).toBeInTheDocument();
    expect(within(card).getByText("Rules not within policy").closest("details")).toHaveAttribute("open");
    expect(within(card).getByText("34.10% is above the 30.00% target.")).toBeInTheDocument();
    expect(within(card).queryByText("Affordability figures")).not.toBeInTheDocument(); // left out for this question
    fireEvent.click(within(card).getByRole("button", { name: "Documents of PL-0001" }));
    expect(onAction.mock.calls[0][0].userMessage).toBe("Show the documents for PL-0001.");
  });

  it("draws nothing for a chart, a flowchart or a form whose data is not what it should be", () => {
    const bad = surface(
      [
        { id: "root", component: "Card", child: "c" },
        { id: "c", component: "Column", children: ["bar", "flow", "form"] },
        { id: "bar", component: "BarChart", data: { "@path": "/s" } },
        { id: "flow", component: "Flowchart", data: { "@path": "/g" } },
        { id: "form", component: "FilterForm", form: { "@path": "/f" } },
      ],
      { s: [{ label: "A", value: "3" }], g: { nodes: [{ id: "a", label: "A" }], edges: [{ from: "a", to: "z" }] }, f: { base: "Show", submit: "Go", fields: [] } },
    );
    const { container } = render(<A2uiMessages messages={[bad]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("can not be made to ask anything but a question from a form", () => {
    // The form's own question is checked like any other: an overlong one never leaves the card.
    const onAction = vi.fn<(action: A2uiAction) => void>();
    const long = "x".repeat(450);
    const message = surface(
      [
        { id: "root", component: "Card", child: "form" },
        { id: "form", component: "FilterForm", form: { "@path": "/f" } },
      ],
      { f: { base: "Show", submit: "Go", fields: [{ name: "a", label: "A", phrase: "{}", options: [{ value: "v", label: long }] }] } },
    );
    render(<A2uiMessages messages={[message]} onAction={onAction} />);
    expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("A"), { target: { value: "v" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect(onAction).toHaveBeenCalledTimes(1); // 450 characters is within the limit
  });
});

describe("SamplesScreen", () => {
  it("shows every sample, the message behind it, and what a button would ask", () => {
    render(<SamplesScreen />);
    expect(screen.getAllByTestId("a2ui-surface")).toHaveLength(SAMPLES.length);
    expect(screen.getAllByText("The message the server sends")).toHaveLength(SAMPLES.length);
    const notes = screen.getAllByTestId("layout-note").map((n) => n.textContent);
    expect(notes.filter((n) => n?.startsWith("Laid out by the model"))).toHaveLength(SAMPLES.filter((s) => s.layout === "model").length);
    fireEvent.click(screen.getAllByRole("button", { name: "Summarise" })[0]);
    expect(screen.getByRole("status")).toHaveTextContent("Summarise PL-0001.");
  });
});
