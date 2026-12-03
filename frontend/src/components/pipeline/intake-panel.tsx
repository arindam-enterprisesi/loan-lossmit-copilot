"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { SELECT_CLASS } from "@/components/documents/select-class";
import { ErrorNotice } from "@/components/shared/error-notice";
import { ReasonDialog } from "@/components/shared/reason-dialog";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getIntake, recordCaseEvent } from "@/lib/api";
import { formatDate, formatDateTime, formatMoney } from "@/lib/format";
import { EVENT_KIND_LABEL, EVENT_KINDS, type CaseEvent, type CaseEventKind, type Intake } from "@/lib/intake-types";

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const validDate = (value: string): string | null =>
  DATE.test(value) && !Number.isNaN(Date.parse(value)) ? null : "Enter the date as YYYY-MM-DD.";
const messageOf = (e: unknown, fallback: string): string => (e instanceof Error ? e.message : fallback);

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-semibold text-muted-foreground">{label}</dt>
      <dd className="text-sm text-navy">{value}</dd>
    </div>
  );
}

const recordedLine = (e: CaseEvent): string => `Recorded by ${e.recorded_by.name} on ${formatDateTime(e.recorded_at)}`;

/**
 * Where the case starts: the investor and loan status with their source, the rule set chosen for that
 * investor, and the dates a person recorded. A correction needs a reason and keeps the earlier value.
 */
export function IntakePanel({ caseId, onRecorded }: { caseId: string; onRecorded?: () => void }) {
  const [intake, setIntake] = useState<Intake | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [kind, setKind] = useState<CaseEventKind | "">("");
  const [date, setDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [correcting, setCorrecting] = useState<CaseEvent | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const next = await getIntake(caseId);
      if (!alive.current) return;
      setIntake(next);
      setError(null);
    } catch (e) {
      if (alive.current) setError(messageOf(e, "Could not load the intake."));
    }
  }, [caseId]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  const recorded = new Set(intake?.events.map((e) => e.kind));
  const free = EVENT_KINDS.filter((k) => !recorded.has(k));
  const chosen = kind && free.includes(kind) ? kind : free[0];
  const current = intake?.events.filter((e) => e.current) ?? [];

  const done = (next: Intake) => {
    if (!alive.current) return;
    setIntake(next);
    onRecorded?.();
  };

  const record = async () => {
    if (!chosen || validDate(date)) return;
    setBusy(true);
    setFormError(null);
    try {
      done(await recordCaseEvent(caseId, { kind: chosen, event_date: date }));
      if (alive.current) setDate("");
    } catch (e) {
      if (alive.current) setFormError(messageOf(e, "The date could not be recorded."));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const loan = intake?.loan_record;

  return (
    <section aria-labelledby="intake-heading" data-testid="intake" className="space-y-4 rounded-xl border bg-card p-4">
      <h2 id="intake-heading" className="text-lg">
        Intake
      </h2>
      {error ? <ErrorNotice message={error} onRetry={() => void load()} /> : null}
      {!intake ? (
        error ? null : (
          <CardsSkeleton count={1} label="Loading the intake" />
        )
      ) : (
        <>
          {loan ? (
            <div className="space-y-2">
              <dl className="grid gap-3 sm:grid-cols-3">
                <Fact label="Investor" value={loan.investor} />
                <Fact label="Loan number" value={loan.loan_number} />
                <Fact label="Months delinquent" value={String(loan.months_delinquent)} />
                <Fact label="Arrears" value={`${formatMoney(loan.arrears_amount)} ${loan.currency_code}`} />
                <Fact label="Next due date" value={formatDate(loan.next_due_date)} />
                {intake.rule_set ? <Fact label="Rule set" value={`${intake.rule_set.name}, version ${intake.rule_set.version} (${intake.rule_set.label})`} /> : null}
              </dl>
              <p className="text-xs text-muted-foreground">Loan status source: {loan.source_label}</p>
              {intake.rule_set_source ? <p className="text-xs text-muted-foreground">Rule set source: {intake.rule_set_source}</p> : null}
            </div>
          ) : null}
          {intake.message ? (
            <p role="note" className="rounded-lg border border-gold/50 bg-gold/10 px-3 py-2 text-sm text-navy">
              {intake.message}
            </p>
          ) : null}

          {current.length === 0 ? (
            <p className="text-sm text-muted-foreground">No dates recorded yet.</p>
          ) : (
            <ul aria-label="Recorded dates" className="space-y-3">
              {current.map((e) => {
                const earlier = intake.events.filter((other) => other.kind === e.kind && !other.current);
                return (
                  <li key={e.id} data-testid={`date-${e.kind}`} className="space-y-1">
                    <div className="flex flex-wrap items-baseline gap-3">
                      <span className="text-sm font-semibold text-navy">{EVENT_KIND_LABEL[e.kind]}</span>
                      <span className="text-sm tabular-nums">{formatDate(e.event_date)}</span>
                      <Button variant="ghost" size="sm" onClick={() => setCorrecting(e)} aria-label={`Correct ${EVENT_KIND_LABEL[e.kind]}`}>
                        Correct
                      </Button>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {recordedLine(e)}
                      {e.reason ? `. Reason: ${e.reason}` : ""}
                    </p>
                    {earlier.length > 0 ? (
                      <details>
                        <summary className="cursor-pointer text-xs text-teal">Earlier values ({earlier.length})</summary>
                        <ul className="ml-4 mt-1 space-y-1">
                          {earlier.map((old) => (
                            <li key={old.id} className="text-xs text-muted-foreground">
                              {formatDate(old.event_date)}. {recordedLine(old)}
                              {old.reason ? `. Reason: ${old.reason}` : ""}
                            </li>
                          ))}
                        </ul>
                      </details>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}

          {chosen ? (
            <form
              className="flex flex-wrap items-end gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                void record();
              }}
            >
              <label className="flex flex-col gap-1 text-xs font-semibold text-muted-foreground">
                Date to record
                <select className={SELECT_CLASS} value={chosen} onChange={(e) => setKind(e.target.value as CaseEventKind)} disabled={busy}>
                  {free.map((k) => (
                    <option key={k} value={k}>
                      {EVENT_KIND_LABEL[k]}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-muted-foreground">
                Date
                <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} disabled={busy} />
              </label>
              <Button type="submit" variant="outline" disabled={busy || validDate(date) !== null}>
                Record date
              </Button>
            </form>
          ) : null}
          {formError ? (
            <p role="alert" className="text-sm text-danger">
              {formError}
            </p>
          ) : null}
        </>
      )}

      <ReasonDialog
        open={correcting !== null}
        onOpenChange={(open) => {
          if (!open) setCorrecting(null);
        }}
        title={correcting ? `Correct: ${EVENT_KIND_LABEL[correcting.kind]}` : "Correct a date"}
        description="The earlier value is kept, with who changed it, when and why."
        note={correcting ? `Recorded now: ${formatDate(correcting.event_date)}` : undefined}
        confirmLabel="Save correction"
        maxLength={1000}
        field={{ label: "Correct date (YYYY-MM-DD)", initialValue: correcting?.event_date ?? "", validate: validDate }}
        onConfirm={async (reason, value) => {
          if (!correcting) return;
          done(await recordCaseEvent(caseId, { kind: correcting.kind, event_date: value, corrects: correcting.id, reason }));
        }}
      />
    </section>
  );
}
