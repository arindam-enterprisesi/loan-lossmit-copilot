import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api-error";
import type { AgentName, AgentRun, RunStatus } from "./copilot-types";
import type { Job } from "./types";

// The mock flag makes the polling quick; getJob is staged by each test.
vi.mock("./api", () => ({ USE_MOCKS: true, getJob: vi.fn() }));
import { getJob } from "./api";
import { useAgentRun } from "./use-agent-run";

const job = vi.mocked(getJob);

interface Answer {
  run_status: RunStatus;
  agent_runs: AgentRun[];
  label: string;
}
/** An answer that looks finished: it is what a screen shows while a new report is still being written. */
const previous: Answer = { run_status: "succeeded", agent_runs: [], label: "previous report" };
const fresh: Answer = { run_status: "succeeded", agent_runs: [], label: "new report" };

const running = (stage: string, progress: number): Job =>
  ({ id: "job-1", kind: "underwriting_agents", status: "running", stage, progress, error: null }) as Job;
const ended = (status: "succeeded" | "failed", error: string | null = null): Job =>
  ({ id: "job-1", kind: "underwriting_agents", status, stage: "done", progress: 1, error }) as Job;

interface Overrides {
  start?: () => Promise<string | null>;
  rerun?: () => Promise<string | null>;
  latest?: () => Promise<Answer>;
}

const setup = (overrides: Overrides = {}) => {
  const fetchLatest = vi.fn<(caseId: string) => Promise<Answer>>(overrides.latest ?? (() => Promise.resolve(previous)));
  const start = vi.fn<(caseId: string) => Promise<string | null>>(overrides.start ?? (() => Promise.resolve("job-1")));
  const rerun = vi.fn<(caseId: string, agent: AgentName) => Promise<string | null>>(overrides.rerun ?? (() => Promise.resolve("job-1")));
  const hook = renderHook(() => useAgentRun<Answer>({ caseId: "c1", fetchLatest, start, rerun }));
  return { hook, fetchLatest, start, rerun };
};

beforeEach(() => job.mockReset());

describe("useAgentRun following the job of a run", () => {
  it("keeps working while the job runs, even though the latest report looks finished, and shows its stage", async () => {
    job.mockResolvedValue(running("researching", 0.3));
    const { hook, fetchLatest } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));
    expect(hook.result.current.working).toBe(false);

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.job?.stage).toBe("researching"));
    expect(hook.result.current.working).toBe(true);
    expect(hook.result.current.job?.progress).toBe(0.3);
    // The old way would have stopped here, because the latest report is not busy. It must not be asked again.
    expect(fetchLatest).toHaveBeenCalledTimes(1);
  });

  it("loads the new report when the job succeeds, and stops working", async () => {
    job.mockResolvedValue(ended("succeeded"));
    let call = 0;
    const { hook, fetchLatest } = setup({ latest: () => Promise.resolve(call++ === 0 ? previous : fresh) });
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.data?.label).toBe("new report"));
    await waitFor(() => expect(hook.result.current.working).toBe(false));
    expect(fetchLatest).toHaveBeenCalledTimes(2);
    expect(hook.result.current.error).toBeNull();
  });

  it("shows the job's own reason when it fails", async () => {
    job.mockResolvedValue(ended("failed", "No documents have been read for this case yet, so there is nothing to analyse."));
    const { hook } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.error?.message).toMatch(/No documents have been read/));
    expect(hook.result.current.working).toBe(false);
  });

  it("says plainly that the agents did not finish when a failed job gives no reason", async () => {
    job.mockResolvedValue(ended("failed", null));
    const { hook } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.error?.message).toBe("The agents did not finish."));
  });

  it("starts again from the retry of a failed run", async () => {
    job.mockResolvedValueOnce(ended("failed", "The agents could not be run.")).mockResolvedValue(running("planning", 0.1));
    const { hook, start } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));
    await act(async () => hook.result.current.start());
    await waitFor(() => expect(hook.result.current.error).not.toBeNull());

    await act(async () => hook.result.current.error?.retry());

    await waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(hook.result.current.working).toBe(true));
  });

  it("follows the job of a re-run of one agent in the same way", async () => {
    job.mockResolvedValue(running("checking", 0.6));
    const { hook, rerun } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.rerun("critic"));

    expect(rerun).toHaveBeenCalledWith("c1", "critic");
    await waitFor(() => expect(hook.result.current.job?.stage).toBe("checking"));
    expect(hook.result.current.working).toBe(true);
  });

  it("keeps asking when one check of the job fails, without calling the run failed", async () => {
    job.mockRejectedValueOnce(new Error("network down")).mockResolvedValue(running("planning", 0.2));
    const { hook } = setup();
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.jobError).toBe("network down"));
    expect(hook.result.current.error).toBeNull(); // the run itself is not failed
    expect(hook.result.current.working).toBe(true);
    await waitFor(() => expect(hook.result.current.job?.stage).toBe("planning"));
    expect(hook.result.current.jobError).toBeNull(); // and it recovered on the next check
  });

  it("shows a start that is refused, and does not start following anything", async () => {
    const { hook } = setup({ start: () => Promise.reject(new ApiError(422, "No documents to read")) });
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.error?.message).toBe("No documents to read"));
    expect(hook.result.current.working).toBe(false);
    expect(job).not.toHaveBeenCalled();
  });
});

describe("useAgentRun when the backend names no job", () => {
  it("falls back to asking for the latest report until it is no longer busy", async () => {
    const busy: Answer = { run_status: "running", agent_runs: [], label: "writing" };
    let call = 0;
    const { hook, fetchLatest } = setup({
      start: () => Promise.resolve(null),
      latest: () => Promise.resolve(call++ < 2 ? busy : fresh),
    });
    await waitFor(() => expect(hook.result.current.loaded).toBe(true));

    await act(async () => hook.result.current.start());

    await waitFor(() => expect(hook.result.current.data?.label).toBe("new report"), { timeout: 4000 });
    expect(fetchLatest.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(job).not.toHaveBeenCalled();
  });
});
