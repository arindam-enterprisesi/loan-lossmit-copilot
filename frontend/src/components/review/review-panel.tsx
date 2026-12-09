"use client";

import { useState } from "react";
import { FlagChip } from "@/components/shared/flag-chip";
import { ReasonDialog } from "@/components/shared/reason-dialog";
import { Button } from "@/components/ui/button";
import { REASON_MAX } from "@/lib/copilot";
import type { Review, ReviewRecord, ReviewState } from "@/lib/copilot-types";
import { formatDate } from "@/lib/format";

export const REVIEW_STATE_LABEL: Record<ReviewState, string> = {
  not_reviewed: "No review recorded",
  awaiting_second: "Waiting for a second reviewer",
  returned: "Returned to the first reviewer",
  reviewed: "Reviews recorded",
};

const NEXT: Record<ReviewState, string> = {
  not_reviewed: "The first reviewer signs off below. A different person then records the second review.",
  awaiting_second:
    "A different loss mitigation specialist records the second review with Sign off review, or returns the report with a reason. " +
    "Until then only the first reviewer can change this case.",
  returned:
    "The first reviewer deals with the reason and signs off again; the report then goes back for the second review. " +
    "Until then only the first reviewer can change this case.",
  reviewed: "No review is outstanding.",
};

const recordLabel = (r: ReviewRecord) =>
  r.outcome === "returned" ? "Returned by the second reviewer" : r.stage === "second" ? "Second review" : "First review";

/** Where the second review stands: why it is needed, what was recorded and by whom, and the return. */
export function ReviewPanel({ review, onReturn }: { review: Review; onReturn: (reason: string) => Promise<void> }) {
  const [returning, setReturning] = useState(false);
  if (!review.second_required && !review.records.some((r) => r.stage === "second")) return null;

  return (
    <section aria-labelledby="second-review-heading" className="space-y-3 rounded-xl border border-navy/20 bg-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="second-review-heading" className="text-lg">
            Second review
          </h2>
          <p className="text-xs text-muted-foreground">Records a review. Not a decision.</p>
        </div>
        <FlagChip tone={review.state === "reviewed" ? "success" : review.state === "returned" ? "danger" : "info"}>
          {REVIEW_STATE_LABEL[review.state]}
        </FlagChip>
      </div>

      {review.second_required ? (
        <>
          <ul aria-label="Why a second review is needed" className="list-disc pl-5 text-sm text-navy">
            {review.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          <p className="text-sm text-muted-foreground">{NEXT[review.state]}</p>
        </>
      ) : null}

      {review.records.length > 0 ? (
        <ul aria-label="Review records" className="space-y-1 text-sm text-muted-foreground">
          {review.records.map((r) => (
            <li key={`${r.by}-${r.at}`}>
              <span className="font-semibold text-navy">{recordLabel(r)}</span> · {r.by} · {formatDate(r.at)}
              {r.current ? "" : " · on an earlier version"}
              {r.note ? ` · ${r.note}` : ""}
            </li>
          ))}
        </ul>
      ) : null}

      {review.state === "awaiting_second" ? (
        <Button variant="outline" onClick={() => setReturning(true)}>
          Return with a reason
        </Button>
      ) : null}
      <ReasonDialog
        open={returning}
        onOpenChange={setReturning}
        title="Return the report"
        description="The report goes back to the first reviewer with your reason. The second review stays outstanding."
        confirmLabel="Return report"
        maxLength={REASON_MAX}
        onConfirm={onReturn}
      />
    </section>
  );
}
