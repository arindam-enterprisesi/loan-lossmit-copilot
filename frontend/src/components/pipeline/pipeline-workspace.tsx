"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ComplianceClockPanel } from "@/components/compliance/compliance-clock-panel";
import { RunProgress } from "@/components/copilot/run-progress";
import { SELECT_CLASS } from "@/components/documents/select-class";
import { RuleSetBanner } from "@/components/recommendation/rule-set-banner";
import { ErrorNotice } from "@/components/shared/error-notice";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { getPipeline, startPipeline } from "@/lib/api";
import { actionLink, jobActive, pipelineJobLabel, startLabel } from "@/lib/pipeline";
import type { Pipeline } from "@/lib/pipeline-types";
import type { Case, Pillar } from "@/lib/types";
import { useJobPoll } from "@/lib/use-job";
import { EventLog } from "./event-log";
import { IntakePanel } from "./intake-panel";
import { StageList } from "./stage-list";

const messageOf = (e: unknown, fallback: string): string => (e instanceof Error ? e.message : fallback);

/**
 * The loss mitigation pipeline for one case. The next thing to do is at the top, then every stage with its
 * status, then the log. Starting runs what code can; it stops where a person must act and confirms nothing.
 */
export function PipelineWorkspace({ cases, pillar }: { cases: Case[]; pillar: Pillar }) {
  const [caseId, setCaseId] = useState(cases[0]?.id ?? "");
  const [pipeline, setPipeline] = useState<Pipeline | null>(null);
  const [error, setError] = useState<{ message: string; retry: () => void } | null>(null);
  const [starting, setStarting] = useState(false);
  /** Counts the dates recorded here, so that the log is read again. */
  const [recorded, setRecorded] = useState(0);
  /** The job being followed. */
  const [jobId, setJobId] = useState<string | null>(null);
  /** The case on screen: an answer that arrives for another one is dropped. */
  const shown = useRef(caseId);

  const load = useCallback(async (id: string) => {
    try {
      const next = await getPipeline(id);
      if (shown.current !== id) return;
      setPipeline(next);
      setError(null);
      setJobId(next.job && jobActive(next.job) ? next.job.id : null);
    } catch (e) {
      if (shown.current !== id) return;
      setError({ message: messageOf(e, "Could not load the pipeline."), retry: () => void load(id) });
    }
  }, []);

  useEffect(() => {
    shown.current = caseId;
    setPipeline(null);
    setError(null);
    setJobId(null);
    setStarting(false);
    if (caseId) void load(caseId);
  }, [caseId, load]);

  const { job, error: askError } = useJobPoll(jobId, () => {
    setJobId(null);
    void load(caseId);
  });

  // Each new step of the running job moves a stage on.
  const step = job?.stage ?? null;
  useEffect(() => {
    if (step) void load(shown.current);
  }, [step, load]);

  const onStart = async () => {
    const id = caseId;
    setStarting(true);
    setError(null);
    try {
      const started = await startPipeline(id);
      if (shown.current !== id) return;
      setJobId(started.id);
      await load(id);
    } catch (e) {
      if (shown.current === id) setError({ message: messageOf(e, "Could not start the pipeline."), retry: () => void onStart() });
    } finally {
      if (shown.current === id) setStarting(false);
    }
  };

  const running = jobId !== null || jobActive(pipeline?.job ?? null);
  const action = pipeline?.next_action ?? null;
  const link = action && !running ? actionLink(action, pillar) : null;
  const failure = !running && pipeline?.job?.status === "failed" ? (pipeline.job.error ?? "The run did not finish.") : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-xs font-semibold text-muted-foreground">
          Case
          <select className={SELECT_CLASS} value={caseId} onChange={(e) => setCaseId(e.target.value)}>
            {cases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
        <Button onClick={() => void onStart()} disabled={!pipeline || starting || running}>
          {running ? "Running…" : startLabel(action)}
        </Button>
      </div>

      {error ? <ErrorNotice message={error.message} onRetry={error.retry} /> : null}

      {!pipeline ? (
        error ? null : (
          <CardsSkeleton count={4} label="Loading the pipeline" />
        )
      ) : (
        <>
          <section aria-labelledby="next-heading" data-testid="next-action" className="space-y-2 rounded-xl border-2 border-navy/20 bg-card p-4">
            <h2 id="next-heading" className="text-lg">
              Next action
            </h2>
            <p className="text-sm text-navy">{pipeline.next_action.message}</p>
            {link ? (
              <Link href={link.href} className="text-sm font-semibold text-teal underline underline-offset-4">
                {link.label}
              </Link>
            ) : null}
          </section>

          {running ? (
            <RunProgress
              job={job ?? pipeline.job}
              hasPreviousReport={false}
              askFailed={Boolean(askError)}
              label={pipelineJobLabel(job ?? pipeline.job)}
              note="The pipeline runs the stages in order and stops where a person must act."
            />
          ) : null}
          {failure ? <ErrorNotice message={failure} onRetry={() => void onStart()} /> : null}

          {pipeline.rule_set ? (
            <RuleSetBanner ruleSet={pipeline.rule_set} />
          ) : (
            <p role="note" className="rounded-xl border border-gold/50 bg-gold/10 px-4 py-3 text-sm text-navy">
              No rule set is selected: the case has no loan record naming an investor with a configured rule set.
            </p>
          )}

          <IntakePanel
            key={`intake-${caseId}`}
            caseId={caseId}
            onRecorded={() => {
              setRecorded((n) => n + 1);
              void load(caseId);
            }}
          />

          <ComplianceClockPanel
            key={`clock-${caseId}`}
            caseId={caseId}
            version={recorded}
            onChanged={() => {
              setRecorded((n) => n + 1);
              void load(caseId);
            }}
          />

          <StageList stages={pipeline.stages} />

          <EventLog key={caseId} caseId={caseId} version={`${recorded}:${pipeline.job?.id ?? ""}:${pipeline.job?.status ?? ""}:${step ?? ""}`} />
        </>
      )}
    </div>
  );
}
