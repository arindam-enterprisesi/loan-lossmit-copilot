import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { confirmProfileItem, getPipeline, startPipeline } from "@/lib/api";
import { ApiError } from "@/lib/api-error";
import { ANGELA_CASE_ID, mockCases } from "@/mocks/data";
import { getPipelineMock, resetMockStore } from "@/mocks/store";
import { PipelineWorkspace } from "./pipeline-workspace";

// The demo calls, wrapped so that a failure can be staged.
vi.mock("@/lib/api", async (original) => {
  const real = await original<typeof import("@/lib/api")>();
  return { ...real, getPipeline: vi.fn(real.getPipeline), startPipeline: vi.fn(real.startPipeline) };
});

const BLOCKED = /\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b/i;
const angela = mockCases.filter((c) => c.id === ANGELA_CASE_ID);
const renderScreen = () => render(<PipelineWorkspace cases={angela} pillar="loss_mitigation" />);

const stage = (name: string) => screen.getByTestId(`stage-${name}`);
const next = () => within(screen.getByTestId("next-action"));
const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  resetMockStore();
  vi.useFakeTimers({ shouldAdvanceTime: true });
});
afterEach(() => vi.useRealTimers());

describe("PipelineWorkspace", () => {
  it("shows a loading state, then every stage not started and the next action", async () => {
    renderScreen();
    expect(screen.getByRole("status", { name: "Loading the pipeline" })).toBeInTheDocument();

    expect(await screen.findByTestId("next-action")).toHaveTextContent("Start the pipeline.");
    const items = within(screen.getByRole("list", { name: "Stages" })).getAllByRole("listitem");
    expect(items).toHaveLength(8);
    expect(items.every((li) => li.dataset.status === "not_started")).toBe(true);
    expect(screen.getByTestId("rule-set-banner")).toHaveTextContent("Illustrative");
    expect(await screen.findByText("No events yet")).toBeInTheDocument();
  });

  it("runs to the confirmation and says what is waiting on the person, with a link to it", async () => {
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Start pipeline" }));

    expect(await screen.findByTestId("run-progress")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Running…" })).toBeDisabled();
    await pass(6000);

    await waitFor(() => expect(stage("confirmation")).toHaveAttribute("data-status", "waiting"));
    expect(screen.queryByTestId("run-progress")).not.toBeInTheDocument();
    expect(stage("confirmation")).toHaveTextContent("Waiting for you");
    expect(stage("confirmation")).toHaveTextContent("Confirm or correct the hardship reason, onset, duration and intent.");
    expect(stage("rules")).toHaveAttribute("data-status", "not_started");
    expect(next().getByRole("link", { name: "Open Hardship and budget" })).toHaveAttribute("href", "/loss-mitigation/hardship-budget");
    expect(within(await screen.findByRole("list", { name: "Events" })).getByText("lm.pipeline_requested")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(BLOCKED);
  });

  it("opens on a pass the confirmations resumed, and ends at the report", async () => {
    const first = renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Start pipeline" }));
    await pass(6000);
    await waitFor(() => expect(stage("confirmation")).toHaveAttribute("data-status", "waiting"));
    for (const key of ["primary_reason", "onset", "duration", "intent"] as const) await confirmProfileItem(ANGELA_CASE_ID, { key, action: "confirm" });

    first.unmount(); // she confirms on the other screen, then comes back
    renderScreen();
    expect(await screen.findByTestId("run-progress")).toBeInTheDocument();
    await pass(8000);

    await waitFor(() => expect(stage("report")).toHaveAttribute("data-status", "done"));
    expect(next().getByRole("link", { name: "Open the recommendation" })).toHaveAttribute("href", "/loss-mitigation/recommendation");
    expect(document.body.textContent).not.toMatch(BLOCKED);
  });

  it("says when the pipeline cannot be loaded, and loads it on another try", async () => {
    vi.mocked(getPipeline).mockRejectedValueOnce(new ApiError(502, "The server could not be reached. Is the backend running?"));
    renderScreen();

    expect(await screen.findByRole("alert")).toHaveTextContent("The server could not be reached.");
    expect(screen.queryByTestId("next-action")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("next-action")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says when a start is refused, and keeps the stages on the screen", async () => {
    vi.mocked(startPipeline).mockRejectedValueOnce(new ApiError(403, "Your role cannot do this"));
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "Start pipeline" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Your role cannot do this");
    expect(screen.getByRole("list", { name: "Stages" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start pipeline" })).toBeEnabled();
  });

  it("shows why the last run did not finish, and a missing rule set", async () => {
    const view = getPipelineMock(ANGELA_CASE_ID);
    const failed = { id: "j1", kind: "lm_pipeline", status: "failed" as const, progress: 0.6, stage: "report", error: "The report could not be written." };
    vi.mocked(getPipeline).mockResolvedValueOnce({ ...view, job: failed, rule_set: null });
    renderScreen();

    expect(await screen.findByRole("alert")).toHaveTextContent("The report could not be written.");
    expect(screen.getByText(/No rule set is selected/)).toBeInTheDocument();
    expect(screen.queryByTestId("rule-set-banner")).not.toBeInTheDocument();
  });
});
