"use client";

import { Check, CircleAlert, Clock, Loader2 } from "lucide-react";
import { useState } from "react";
import { FlagChip } from "@/components/shared/flag-chip";
import { useToast } from "@/components/shared/toast";
import { Button } from "@/components/ui/button";
import type { AgentName, AgentRun, RunLogEntry } from "@/lib/copilot-types";
import { AGENT_JOB, AGENT_LABEL, AGENT_ORDER, AGENT_STATUS_LABEL, AGENT_STATUS_TONE, agentSteps, RUN_LOG_LABEL } from "@/lib/copilot";
import { formatDate } from "@/lib/format";

const ICON = {
  waiting: Clock,
  running: Loader2,
  done: Check,
  failed: CircleAlert,
} as const;

interface AgentStepsProps {
  runs: AgentRun[];
  /** Runs one agent again, alone. A failure is thrown and shown as a message. */
  onRerun: (agent: AgentName) => Promise<void>;
}

/** Re-runs one agent, remembers which while it does, and shows a failure as a message. */
function useRerun(onRerun: (agent: AgentName) => Promise<void>) {
  const toast = useToast();
  const [rerunning, setRerunning] = useState<AgentName | null>(null);

  const rerun = async (agent: AgentName) => {
    setRerunning(agent);
    try {
      await onRerun(agent);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : `Could not re-run the ${AGENT_LABEL[agent]}.`, { retry: () => rerun(agent) });
    } finally {
      setRerunning(null);
    }
  };

  return { rerunning, rerun };
}

/**
 * The three agents in order, each with its job and where it stands: waiting, running, done or failed. A
 * failed agent can be run again on its own, without starting the others over. If one fails the report
 * still completes and says that section is not available (Feature Design 6.5).
 */
export function AgentSteps({ runs, onRerun }: AgentStepsProps) {
  const { rerunning, rerun } = useRerun(onRerun);

  return (
    <ol aria-label="Agent progress" className="grid gap-3 md:grid-cols-3">
      {agentSteps(runs).map((run, i) => {
        const Icon = ICON[run.status];
        return (
          <li
            key={run.agent}
            data-testid={`agent-${run.agent}`}
            data-status={run.status}
            className="flex flex-col gap-2 rounded-xl border bg-card p-4"
          >
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-base text-navy">
                <span className="flex size-6 items-center justify-center rounded-full bg-panel text-xs font-semibold text-muted-foreground" aria-hidden>
                  {i + 1}
                </span>
                {AGENT_LABEL[run.agent]}
              </h3>
              <FlagChip tone={AGENT_STATUS_TONE[run.status]}>
                <Icon className={run.status === "running" ? "mr-1 size-3 animate-spin" : "mr-1 size-3"} aria-hidden />
                {AGENT_STATUS_LABEL[run.status]}
              </FlagChip>
            </div>
            <p className="text-xs text-muted-foreground">{AGENT_JOB[run.agent]}</p>
            {run.attempt > 1 ? <p className="text-xs text-muted-foreground">Attempt {run.attempt}</p> : null}
            {run.status === "done" && run.summary ? <p className="text-sm text-navy">{run.summary}</p> : null}
            {run.status === "done" && run.finished_at ? <p className="text-xs text-muted-foreground">Finished {formatDate(run.finished_at)}</p> : null}
            {run.status === "failed" ? (
              <>
                <p role="alert" className="text-sm text-danger">
                  {run.error ?? `The ${AGENT_LABEL[run.agent]} did not finish.`}
                </p>
                <div>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label={`Re-run the ${AGENT_LABEL[run.agent]}`}
                    disabled={rerunning !== null}
                    onClick={() => rerun(run.agent)}
                  >
                    Re-run
                  </Button>
                </div>
              </>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

const isStep = (agent: RunLogEntry["agent"]): agent is AgentName => (AGENT_ORDER as string[]).includes(agent);

const unfinished = (entry: RunLogEntry): string =>
  entry.failed === entry.runs ? "It did not finish, so its part is not available." : `${entry.failed} of ${entry.runs} runs did not finish. Those parts are not available.`;

/**
 * Every agent that ran: how often, the written procedures it was given and each tool it called. A part that did
 * not finish says it is not available. The Supervisor and its sub-agents are run again by re-running the Researcher.
 */
export function RunLog({ entries, onRerun }: { entries: RunLogEntry[]; onRerun: (agent: AgentName) => Promise<void> }) {
  const { rerunning, rerun } = useRerun(onRerun);
  if (entries.length === 0) return null;
  return (
    <details className="rounded-xl border bg-card p-4" data-testid="run-log">
      <summary className="cursor-pointer text-sm font-semibold text-navy">
        Run log
        {entries.some((e) => e.failed > 0) ? <span className="ml-2 font-normal text-danger">Some parts are not available</span> : null}
      </summary>
      <ul aria-label="Run log" className="mt-3 divide-y">
        {entries.map((entry) => {
          const again: AgentName = isStep(entry.agent) ? entry.agent : "researcher";
          return (
            <li key={entry.agent} data-testid={`log-${entry.agent}`} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-semibold text-navy">{RUN_LOG_LABEL[entry.agent]}</h3>
                <span className="text-xs text-muted-foreground">{entry.runs === 1 ? "1 run" : `${entry.runs} runs`}</span>
                {entry.failed > 0 ? <FlagChip tone="danger">Not available</FlagChip> : null}
              </div>
              {entry.failed > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm text-danger">{unfinished(entry)}</p>
                  <Button size="sm" variant="outline" aria-label={`Re-run the ${AGENT_LABEL[again]} for the ${RUN_LOG_LABEL[entry.agent]}`} disabled={rerunning !== null} onClick={() => rerun(again)}>
                    Re-run the {AGENT_LABEL[again]}
                  </Button>
                </div>
              ) : null}
              {entry.skills.length > 0 ? <p className="text-xs text-muted-foreground">Skills: {entry.skills.join(", ")}</p> : null}
              {entry.tool_calls.length > 0 ? (
                <ul aria-label={`Tool calls of the ${RUN_LOG_LABEL[entry.agent]}`} className="list-disc space-y-0.5 pl-5 text-xs text-navy">
                  {entry.tool_calls.map((c, i) => (
                    <li key={`${c.tool}-${i}`}>
                      <span className="font-mono">{c.tool}</span>
                      {c.scope ? ` · ${c.scope}` : ""}
                      {c.error ? <span className="text-danger"> · not available: {c.error}</span> : c.summary ? ` · ${c.summary}` : ""}
                      {c.evidence_refs.length > 0 ? <span className="text-muted-foreground"> · {c.evidence_refs.join(", ")}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
    </details>
  );
}
