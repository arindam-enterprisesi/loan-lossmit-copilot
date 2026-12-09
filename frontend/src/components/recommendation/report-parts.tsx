"use client";

import type { ReactNode } from "react";
import { FlagChip } from "@/components/shared/flag-chip";
import { Button } from "@/components/ui/button";
import type { GuidelineReference, Removal, ReportOption, ReportScenario } from "@/lib/copilot-types";
import { OPTION_LABEL, removalPart, WATERFALL_STATUS_LABEL, WATERFALL_STATUS_TONE } from "@/lib/copilot";

function PassageButton({ id, onOpen }: { id: string; onOpen: (passageId: string) => void }) {
  return (
    <Button size="sm" variant="outline" className="font-mono text-xs" aria-label={`Open passage ${id}`} onClick={() => onOpen(id)}>
      {id}
    </Button>
  );
}

interface ReportOptionsProps {
  options: ReportOption[];
  onOpenPassage: (passageId: string) => void;
  notes?: ReactNode;
}

/** The options as the report keeps them: in the investor's order, never ranked, each with its status and the reason written for it. */
export function ReportOptions({ options, onOpenPassage, notes }: ReportOptionsProps) {
  if (options.length === 0) return null;
  return (
    <section aria-labelledby="options-heading" className="space-y-2">
      <h3 id="options-heading" className="text-base text-navy">
        Options
      </h3>
      <p className="text-xs text-muted-foreground">{"In the investor's order, with the status each had when the report was written. The order is not a ranking, and no status is a decision."}</p>
      <ol aria-label="Options in the report" className="space-y-2">
        {options.map((o) => (
          <li key={o.option} data-testid={`report-option-${o.option}`} className="space-y-1 rounded-lg border bg-card px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-navy">{OPTION_LABEL[o.option] ?? o.option}</span>
              <FlagChip tone={WATERFALL_STATUS_TONE[o.status] ?? "neutral"}>{WATERFALL_STATUS_LABEL[o.status] ?? o.status}</FlagChip>
            </div>
            <p className="text-sm text-navy">{o.reason}</p>
            {o.passage_ids.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {o.passage_ids.map((id) => (
                  <PassageButton key={id} id={id} onOpen={onOpenPassage} />
                ))}
              </div>
            ) : null}
          </li>
        ))}
      </ol>
      {notes}
    </section>
  );
}

/** What-if scenarios, set apart and marked hypothetical: their figures are not stored results and nothing on the case changed. */
export function Scenarios({ scenarios }: { scenarios: ReportScenario[] }) {
  if (scenarios.length === 0) return null;
  return (
    <section aria-labelledby="scenarios-heading" className="space-y-2">
      <h3 id="scenarios-heading" className="text-base text-navy">
        Hypothetical what-if scenarios
      </h3>
      <p className="text-xs text-muted-foreground">Code worked these out to show what would differ. They are not stored results, and nothing on the case has changed.</p>
      <ul className="space-y-2">
        {scenarios.map((s, i) => (
          <li key={`${s.label}-${i}`} data-testid="scenario" className="space-y-1 rounded-lg border border-dashed bg-panel px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <FlagChip tone="warning">Hypothetical</FlagChip>
              <span className="text-sm font-semibold text-navy">{s.label}</span>
            </div>
            <p className="text-sm text-navy">{s.explanation}</p>
            {s.figures.length > 0 ? (
              <ul aria-label={`Hypothetical figures: ${s.label}`} className="space-y-0.5 text-xs text-muted-foreground">
                {s.figures.map((f) => (
                  <li key={f.ref}>
                    <span className="font-mono">{f.ref}</span> = <span className="font-semibold text-navy">{f.value}</span> ({f.working})
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The guideline passages the report relies on, each opening beside the report. */
export function GuidelineReferences({ references, onOpenPassage }: { references: GuidelineReference[]; onOpenPassage: (passageId: string) => void }) {
  if (references.length === 0) return null;
  return (
    <section aria-labelledby="references-heading" className="space-y-2">
      <h3 id="references-heading" className="text-base text-navy">
        Guideline references
      </h3>
      <ul className="space-y-2">
        {references.map((r) => (
          <li key={r.passage_id} className="space-y-1 text-sm text-navy">
            <PassageButton id={r.passage_id} onOpen={onOpenPassage} />
            {r.summary ? <p>{r.summary}</p> : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** What the final checks took out, by place and reason. The removed words are not repeated here. */
export function Removals({ removals }: { removals: Removal[] }) {
  if (removals.length === 0) return null;
  return (
    <section aria-labelledby="removals-heading" className="space-y-2" data-testid="removals">
      <h3 id="removals-heading" className="text-base text-navy">
        Removed by the final checks
      </h3>
      <p className="text-xs text-muted-foreground">Code took these out before the report was saved. The removed text is not shown.</p>
      <ul className="list-disc space-y-1 pl-5 text-sm text-navy">
        {removals.map((r, i) => (
          <li key={`${r.part}-${i}`}>
            {removalPart(r.part)}: {r.reason}
          </li>
        ))}
      </ul>
    </section>
  );
}
