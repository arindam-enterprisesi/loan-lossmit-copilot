import { FlagChip } from "@/components/shared/flag-chip";
import { formatDateTime } from "@/lib/format";
import { STAGE_NAME, STATUS_LABEL, STATUS_TONE } from "@/lib/pipeline";
import type { PipelineStage } from "@/lib/pipeline-types";

/** Every stage in order with where it stands, and why when it is waiting, blocked or failed. */
export function StageList({ stages }: { stages: PipelineStage[] }) {
  return (
    <ol aria-label="Stages" className="divide-y rounded-xl border bg-card">
      {stages.map((s, i) => (
        <li key={s.stage} data-testid={`stage-${s.stage}`} data-status={s.status} className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
          <div className="space-y-0.5">
            <p className="text-sm font-semibold text-navy">
              <span className="mr-2 tabular-nums text-muted-foreground">{i + 1}</span>
              {STAGE_NAME[s.stage]}
            </p>
            {s.reason ? <p className="text-sm text-muted-foreground">{s.reason}</p> : null}
          </div>
          <div className="flex items-center gap-3">
            {s.finished_at ? <span className="text-xs text-muted-foreground">{formatDateTime(s.finished_at)}</span> : null}
            <FlagChip tone={STATUS_TONE[s.status]}>{STATUS_LABEL[s.status]}</FlagChip>
          </div>
        </li>
      ))}
    </ol>
  );
}
