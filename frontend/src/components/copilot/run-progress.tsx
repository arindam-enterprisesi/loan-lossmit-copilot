import { jobStageLabel, progressPercent } from "@/lib/copilot";
import type { Job } from "@/lib/types";

interface RunProgressProps {
  /** The job being followed, or null before its first answer. */
  job: Job | null;
  /** There is already a report on the screen: the new one replaces it when the run ends. */
  hasPreviousReport: boolean;
  /** The last attempt to ask about the job failed (the run itself may be fine). */
  askFailed?: boolean;
  /** The step in words, when this is not a report run. */
  label?: string;
  /** What to expect meanwhile, when this is not a report run. */
  note?: string;
}

/**
 * Where a run stands while the agents work: the step in words and a progress bar. Until the new report is
 * written the screen still shows the previous one (or a seeded sample), so this says so, and says it is
 * running, because otherwise nothing on the page changes for minutes.
 */
export function RunProgress({ job, hasPreviousReport, askFailed = false, label: given, note }: RunProgressProps) {
  const percent = progressPercent(job?.progress);
  const label = given ?? jobStageLabel(job?.stage, job?.status);
  return (
    <section aria-label="Run progress" data-testid="run-progress" className="space-y-2 rounded-xl border bg-card p-4">
      <div className="flex items-baseline justify-between gap-3">
        <p role="status" className="text-sm font-semibold text-navy">
          {label}
        </p>
        <span className="text-xs tabular-nums text-muted-foreground">{percent}%</span>
      </div>
      <div
        role="progressbar"
        aria-label="Progress of the run"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-2 overflow-hidden rounded-full bg-panel"
      >
        <div className="h-full rounded-full bg-navy transition-all" style={{ width: `${percent}%` }} />
      </div>
      <p className="text-xs text-muted-foreground">
        {note ??
          (hasPreviousReport
            ? "A new report is being written. The report below is the previous one; the new one replaces it when the run finishes. A run takes a few minutes."
            : "The report appears here when the run finishes. A run takes a few minutes.")}
      </p>
      {askFailed ? <p className="text-xs text-muted-foreground">Could not check the progress just now; still trying.</p> : null}
    </section>
  );
}
