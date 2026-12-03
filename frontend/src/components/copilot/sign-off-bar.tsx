"use client";

import { useId, useState } from "react";
import { HoldNotice } from "@/components/compliance/hold-notice";
import { FlagChip } from "@/components/shared/flag-chip";
import { SignOffNote } from "@/components/shared/sign-off-note";
import { Button } from "@/components/ui/button";
import type { ReportStatus, SignOff, SignOffResult } from "@/lib/copilot-types";
import { REASON_MAX } from "@/lib/copilot";
import { formatDate } from "@/lib/format";

interface SignOffBarProps {
  signOffs: SignOff[];
  reportStatus: ReportStatus;
  /** Underwriting only: suggested conditions nobody has reviewed. The sign-off waits until each has a decision (Feature Design 6.2). */
  undecided?: number;
  /** Why a sign-off cannot be recorded now, in a sentence. The button waits. */
  blocked?: string;
  /** Loss mitigation only: a second review is outstanding, so "in review" does not mean the report changed. */
  waiting?: boolean;
  /** Loss mitigation only: the case whose compliance clock may hold the sign-off. */
  holdCaseId?: string;
  onSignOff: (note: string) => Promise<SignOffResult>;
}

export const REPORT_STATUS_LABEL: Record<ReportStatus, string> = {
  draft: "Draft",
  in_review: "In review",
  signed_off: "Review signed off",
};

/**
 * "Sign off review. Records a review. Not a decision." It records that a person reviewed this version of the
 * report. It is never a decision about the loan. A change made after a sign-off puts the report back
 * in review and keeps the earlier sign-off, so the bar says so and allows another.
 */
export function SignOffBar({ signOffs, reportStatus, undecided = 0, blocked, waiting, holdCaseId, onSignOff }: SignOffBarProps) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recorded, setRecorded] = useState<SignOffResult | null>(null);
  const noteId = useId();
  const [held, setHeld] = useState(false);
  /** Counts refusals, so that the holds are read again. */
  const [refusals, setRefusals] = useState(0);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await onSignOff(note.trim());
      setRecorded(result);
      setNote("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "The sign-off could not be recorded.");
      setRefusals((n) => n + 1);
    } finally {
      setBusy(false);
    }
  };

  const changedSince = !blocked && !waiting && reportStatus === "in_review" && signOffs.length > 0;
  const blockedId = `${noteId}-blocked`;
  // The most recent sign-off, whichever order the backend lists them in.
  const latestSignOff = signOffs.reduce<SignOff | null>((best, s) => (!best || s.signed_at > best.signed_at ? s : best), null);
  const signedNow = reportStatus === "signed_off";

  return (
    <section aria-labelledby="sign-off-heading" className="space-y-3 rounded-xl border-2 border-navy/20 bg-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="sign-off-heading" className="text-lg">
            Sign off review
          </h2>
          <SignOffNote />
        </div>
        <FlagChip tone={reportStatus === "signed_off" ? "success" : reportStatus === "in_review" ? "info" : "neutral"}>
          {REPORT_STATUS_LABEL[reportStatus]}
        </FlagChip>
      </div>

      {undecided > 0 ? (
        <p id={blockedId} role="note" className="rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
          {undecided === 1 ? "1 suggested condition has" : `${undecided} suggested conditions have`} not been reviewed. Accept, edit or reject
          {undecided === 1 ? " it" : " each one"} to sign off.
        </p>
      ) : null}
      {blocked ? (
        <p id={blockedId} role="note" className="rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
          {blocked}
        </p>
      ) : null}
      {holdCaseId ? (
        <HoldNotice
          caseId={holdCaseId}
          step="sign_off"
          draftType={null}
          version={refusals}
          onHeld={setHeld}
          onOverridden={() => setError(null)}
        />
      ) : null}
      {signedNow && latestSignOff ? (
        <p role="status" className="rounded-lg border border-success/40 bg-success/10 px-3 py-2 text-sm text-navy">
          Review signed off by <span className="font-semibold">{latestSignOff.signed_by}</span> on {formatDate(latestSignOff.signed_at)}, version{" "}
          {latestSignOff.report_version}.
        </p>
      ) : null}
      {changedSince ? (
        <p role="note" className="rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
          The report changed after the last sign-off. Sign off again to record that you reviewed this version.
        </p>
      ) : null}

      <div className="grid gap-1">
        <label htmlFor={noteId} className="text-xs font-semibold text-muted-foreground">
          Note (optional)
        </label>
        <textarea
          id={noteId}
          rows={2}
          maxLength={REASON_MAX}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          disabled={busy}
          className="w-full rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-sm outline-none transition-colors placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50"
        />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={submit} disabled={busy || held || undecided > 0 || Boolean(blocked)} aria-describedby={undecided > 0 || blocked ? blockedId : undefined}>
          Sign off review
        </Button>
        {recorded ? (
          <span role="status" className="text-sm text-success">
            Review recorded.
          </span>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      ) : null}

      {signOffs.length > 0 ? (
        <div>
          <h3 className="text-sm text-navy">Earlier sign-offs</h3>
          <ul aria-label="Sign-offs" className="mt-1 space-y-1 text-sm text-muted-foreground">
            {signOffs.map((s) => (
              <li key={s.id}>
                {s.signed_by} · {formatDate(s.signed_at)} · version {s.report_version}
                {s.current === false ? " · on earlier inputs" : ""}
                {s.note ? ` · ${s.note}` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
