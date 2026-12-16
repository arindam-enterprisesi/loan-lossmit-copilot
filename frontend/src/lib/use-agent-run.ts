"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { USE_MOCKS } from "./api";
import { ApiError } from "./api-error";
import type { AgentName, AgentRun, RunStatus } from "./copilot-types";
import { agentsBusy } from "./copilot";
import { pollIntervalFor, useJobPoll } from "./use-job";
import type { Job } from "./types";

/** What both agent screens need from an answer: where the run stands and how each agent is doing. */
interface Run {
  run_status: RunStatus;
  agent_runs: AgentRun[];
}

interface Options<T extends Run> {
  caseId: string | null;
  fetchLatest: (caseId: string) => Promise<T>;
  /** Starts a run. Answers with the job to follow, or null when the backend names none. */
  start: (caseId: string) => Promise<string | null>;
  rerun: (caseId: string, agent: AgentName) => Promise<string | null>;
}

/** How many times to ask about a run that has produced nothing yet, before saying it is taking too long. */
const MAX_EMPTY_POLLS = 150;

const messageOf = (e: unknown, fallback: string): string => (e instanceof Error ? e.message : fallback);
const isNotFound = (e: unknown): boolean => e instanceof ApiError && e.status === 404;
const isBusy = (d: Run): boolean => d.run_status === "running" || agentsBusy(d.agent_runs);

/**
 * The run behind an agent screen: loads the latest answer for a case, starts the agents, re-runs one.
 *
 * A start answers with the job to follow. While that job is queued or running the screen shows its stage and
 * progress (`job`), and when it ends the latest report is loaded again; a job that failed is shown as an error
 * with its reason. The latest report cannot show this: until the new one is written it is still the previous
 * report (or a seeded sample), which looks finished.
 *
 * If the backend names no job, the old way is used: ask for the latest answer every few seconds while any agent
 * is waiting or running. "None yet" (404) before the first run is a normal state, not an error, and after a
 * start a 404 is also expected for a moment and is waited out. Failures that stop the screen are returned as
 * `error` with the step "Try again" repeats.
 */
export function useAgentRun<T extends Run>({ caseId, fetchLatest, start, rerun }: Options<T>) {
  const [data, setData] = useState<T | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<{ message: string; retry: () => void } | null>(null);
  const [polling, setPolling] = useState(false);
  /** A run was started and nothing has come back yet. */
  const [waitingForFirst, setWaitingForFirst] = useState(false);
  /** The job of the run now being followed. */
  const [jobId, setJobId] = useState<string | null>(null);
  const onStartRef = useRef<() => Promise<void>>(async () => {});
  const fetchRef = useRef(fetchLatest);
  useEffect(() => {
    fetchRef.current = fetchLatest;
  });

  const load = useCallback(async () => {
    if (!caseId) return;
    try {
      const latest = await fetchRef.current(caseId);
      setData(latest);
      setError(null);
      setPolling(isBusy(latest));
    } catch (e) {
      setData(null);
      setPolling(false);
      setError(isNotFound(e) ? null : { message: messageOf(e, "Could not load the result."), retry: () => void load() });
    } finally {
      setLoaded(true);
    }
  }, [caseId]);

  // A different case starts from scratch.
  useEffect(() => {
    setData(null);
    setLoaded(false);
    setError(null);
    setPolling(false);
    setWaitingForFirst(false);
    setJobId(null);
    void load();
  }, [load]);

  // While the agents work, ask again.
  useEffect(() => {
    if (!caseId || !polling) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    let empty = 0;
    const interval = pollIntervalFor(USE_MOCKS);

    const tick = async () => {
      try {
        const latest = await fetchRef.current(caseId);
        if (cancelled) return;
        setData(latest);
        setWaitingForFirst(false);
        if (!isBusy(latest)) {
          setPolling(false);
          return;
        }
      } catch (e) {
        if (cancelled) return;
        if (isNotFound(e) && ++empty <= MAX_EMPTY_POLLS) {
          // Nothing to show yet: the agents have not written anything.
        } else {
          setPolling(false);
          setWaitingForFirst(false);
          setError({
            message: isNotFound(e) ? "The agents are taking longer than expected." : messageOf(e, "Could not check the agents' progress."),
            retry: () => void load(),
          });
          return;
        }
      }
      timer = setTimeout(tick, interval);
    };
    void tick();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [caseId, polling, load]);

  /** Follow the run's job, or poll the latest answer when the backend named none. */
  const follow = useCallback((job: string | null) => {
    if (job) {
      setJobId(job);
    } else {
      setWaitingForFirst(true);
      setPolling(true);
    }
  }, []);

  const onStart = useCallback(async () => {
    if (!caseId) return;
    setError(null);
    try {
      const job = await start(caseId);
      follow(job);
    } catch (e) {
      setError({ message: messageOf(e, "Could not start the agents."), retry: () => void onStart() });
    }
  }, [caseId, start, follow]);

  useEffect(() => {
    onStartRef.current = onStart;
  });

  /** Re-runs one agent. A failure is thrown, so the caller can show it where the person is looking. */
  const onRerun = useCallback(
    async (agent: AgentName) => {
      if (!caseId) return;
      follow(await rerun(caseId, agent));
    },
    [caseId, rerun, follow],
  );

  const onJobDone = useCallback(
    (ended: Job) => {
      setJobId(null);
      // Load the latest report first: loading clears the error, so the job's failure is set after it.
      void load().then(() => {
        if (ended.status === "failed") {
          setError({ message: ended.error ?? "The agents did not finish.", retry: () => void onStartRef.current() });
        }
      });
    },
    [load],
  );
  const { job, error: jobError } = useJobPoll(jobId, onJobDone);

  return {
    data,
    setData,
    loaded,
    error,
    setError,
    working: waitingForFirst || polling || jobId !== null,
    /** The job being followed (stage and progress), or null when there is none. */
    job,
    /** Set when asking about the job failed, though the run itself may be fine. */
    jobError,
    start: onStart,
    rerun: onRerun,
    reload: load,
  };
}
