"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ErrorNotice } from "@/components/shared/error-notice";
import { ReasonDialog } from "@/components/shared/reason-dialog";
import { Button } from "@/components/ui/button";
import { getComplianceClock, overrideTimingHold } from "@/lib/api";
import { holdingItems, stepLabel } from "@/lib/clock";
import type { ComplianceClock, TimingDraftType, TimingItem, TimingStep } from "@/lib/clock-types";
import { formatDate } from "@/lib/format";

interface HoldNoticeProps {
  caseId: string;
  step: TimingStep;
  /** The communication, for a release. */
  draftType: TimingDraftType;
  /** Changes when the holds should be read again. */
  version: number;
  onHeld?: (held: boolean) => void;
  onOverridden?: () => void;
}

/**
 * Why a step is on hold, beside the button it holds, with the override. An override needs a reason, stays
 * visible on the compliance clock and covers this item only.
 */
export function HoldNotice({ caseId, step, draftType, version, onHeld, onOverridden }: HoldNoticeProps) {
  const [clock, setClock] = useState<ComplianceClock | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [overriding, setOverriding] = useState<TimingItem | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const next = await getComplianceClock(caseId);
      if (!alive.current) return;
      setClock(next);
      setError(null);
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : "Could not read the compliance clock.");
    }
  }, [caseId]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load, version]);

  const holding = clock ? holdingItems(clock, step, draftType) : [];
  const held = holding.length > 0;
  useEffect(() => onHeld?.(held), [held]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <ErrorNotice message={error} onRetry={() => void load()} />;
  return (
    <>
      {holding.map((item) => (
        <div key={item.id} data-testid="hold-notice" className="space-y-2 rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
          <p role="note">
            {stepLabel(step, draftType)} is on hold: “{item.title}”{item.due_date ? `, due ${formatDate(item.due_date)}` : ""}.
          </p>
          <Button size="sm" variant="outline" onClick={() => setOverriding(item)}>
            Override hold
          </Button>
        </div>
      ))}
      <ReasonDialog
        open={overriding !== null}
        onOpenChange={(open) => {
          if (!open) setOverriding(null);
        }}
        title="Override this hold"
        description="The step can then proceed. Your reason stays visible on the compliance clock."
        note={overriding?.title}
        confirmLabel="Save override"
        maxLength={1000}
        onConfirm={async (reason) => {
          if (!overriding) return;
          const next = await overrideTimingHold(caseId, overriding.id, { step, draft_type: draftType, reason });
          if (!alive.current) return;
          setClock(next);
          onOverridden?.();
        }}
      />
    </>
  );
}
