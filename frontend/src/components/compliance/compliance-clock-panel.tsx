"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { PassagePanel } from "@/components/guidelines/passage-panel";
import { ErrorNotice } from "@/components/shared/error-notice";
import { FlagChip } from "@/components/shared/flag-chip";
import { ReasonDialog } from "@/components/shared/reason-dialog";
import { ShowWorkingDrawer } from "@/components/shared/show-working-drawer";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { getComplianceClock, markTimingDealtWith, overrideTimingHold } from "@/lib/api";
import { inForce, stepLabel, TIMING_STATUS_LABEL, TIMING_STATUS_TONE } from "@/lib/clock";
import type { ComplianceClock, TimingItem } from "@/lib/clock-types";
import { formatDate, formatDateTime } from "@/lib/format";

/** What a reason is being written for. No hold means "dealt with". */
interface Pending {
  item: TimingItem;
  hold: TimingItem["holds"][number] | null;
}

const SOURCE = { reference_date: "the case's reference date", today: "today" } as const;

interface PanelProps {
  caseId: string;
  /** Changes when a recorded date may have moved an item. */
  version: number;
  onChanged?: () => void;
}

/**
 * What is due on the case and what is on hold. The backend works out every date and status; this shows them
 * with the paragraph each comes from. It never says whether anyone complied.
 */
export function ComplianceClockPanel({ caseId, version, onChanged }: PanelProps) {
  const [clock, setClock] = useState<ComplianceClock | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [passageId, setPassageId] = useState<string | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const next = await getComplianceClock(caseId);
      if (!alive.current) return;
      setClock(next);
      setError(null);
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : "Could not load the compliance clock.");
    }
  }, [caseId]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load, version]);

  return (
    <section aria-labelledby="clock-heading" data-testid="compliance-clock" className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id="clock-heading" className="text-lg">
        Compliance clock
      </h2>
      {error ? <ErrorNotice message={error} onRetry={() => void load()} /> : null}
      {!clock ? (
        error ? null : (
          <CardsSkeleton count={1} label="Loading the compliance clock" />
        )
      ) : (
        <>
          <p className="text-sm text-navy">
            Date in use: {formatDate(clock.date_in_use)} ({SOURCE[clock.date_source]}).
          </p>
          <p role="note" className="rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
            {clock.notice}
          </p>
          {clock.message ? <p className="text-sm text-muted-foreground">{clock.message}</p> : null}
          <ul aria-label="Timing items" className="space-y-3">
            {clock.items.map((item) => (
              <li key={item.id} data-testid={`timing-${item.rule_id}`} className="space-y-2 rounded-lg border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-navy">{item.title}</h3>
                  <FlagChip tone={TIMING_STATUS_TONE[item.status]}>{TIMING_STATUS_LABEL[item.status]}</FlagChip>
                  <FlagChip tone={item.label === "authoritative" ? "success" : "warning"}>
                    {item.label === "authoritative" ? "Authoritative" : "Illustrative"}
                  </FlagChip>
                </div>
                <p className="text-sm text-navy">{item.due_date ? `Due ${formatDate(item.due_date)}` : item.working}</p>
                <div className="flex flex-wrap items-center gap-3">
                  <Button size="sm" variant="ghost" onClick={() => setPassageId(item.passage_id)} aria-label={`Open passage ${item.passage_id}`}>
                    Passage {item.passage_id}
                  </Button>
                  <ShowWorkingDrawer
                    title={item.title}
                    triggerAriaLabel={`Show working for ${item.title}`}
                    steps={[{ label: "Due date", formula: item.working, result: item.due_date ? formatDate(item.due_date) : "Not computed" }]}
                  />
                  {item.status !== "dealt_with" ? (
                    <Button size="sm" variant="outline" onClick={() => setPending({ item, hold: null })} aria-label={`Mark dealt with: ${item.title}`}>
                      Mark dealt with
                    </Button>
                  ) : null}
                </div>
                {item.facts_to_check.length > 0 ? (
                  <ul aria-label={`Facts to check for ${item.title}`} className="list-disc pl-5 text-sm text-navy">
                    {item.facts_to_check.map((fact) => (
                      <li key={fact}>{fact}</li>
                    ))}
                  </ul>
                ) : null}
                {item.holds.map((h) => {
                  const label = stepLabel(h.step, h.draft_type);
                  const live = inForce(item, h.step, h.draft_type);
                  return (
                    <div key={`${h.step}:${h.draft_type}`} className="flex flex-wrap items-center gap-2 text-sm text-navy">
                      <span>
                        {label}: {h.overridden ? "hold overridden" : live ? "on hold" : "not held now"}
                      </span>
                      {live ? (
                        <Button size="sm" variant="outline" onClick={() => setPending({ item, hold: h })} aria-label={`Override hold: ${label}`}>
                          Override hold
                        </Button>
                      ) : null}
                    </div>
                  );
                })}
                {item.actions.length > 0 ? (
                  <ul aria-label={`Actions on ${item.title}`} className="space-y-1 text-xs text-muted-foreground">
                    {item.actions.map((a) => (
                      <li key={`${a.kind}:${a.step}:${a.at}`}>
                        {a.kind === "dealt_with" || !a.step ? "Marked dealt with" : `Hold overridden (${stepLabel(a.step, a.draft_type)})`} by{" "}
                        {a.by.name} on {formatDateTime(a.at)}. Reason: {a.reason}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      )}

      <ReasonDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        title={pending?.hold ? "Override this hold" : "Mark this item dealt with"}
        description={
          pending?.hold
            ? "The step can then proceed. Your reason stays visible here."
            : "Records that you dealt with it; it then holds nothing. It does not say whether anything was complied with."
        }
        note={pending?.item.title}
        confirmLabel={pending?.hold ? "Save override" : "Save"}
        maxLength={1000}
        onConfirm={async (reason) => {
          if (!pending) return;
          const { item, hold } = pending;
          const next = hold
            ? await overrideTimingHold(caseId, item.id, { step: hold.step, draft_type: hold.draft_type, reason })
            : await markTimingDealtWith(caseId, item.id, reason);
          if (!alive.current) return;
          setClock(next);
          onChanged?.();
        }}
      />
      <PassagePanel open={passageId !== null} onOpenChange={(open) => !open && setPassageId(null)} passageId={passageId} />
    </section>
  );
}
