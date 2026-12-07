"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { formatMoney } from "@/lib/format";
import { FIELD, Pill, Section, closed, day } from "../parts";
import type { PartProps } from "../file-screen";

/** Differences and "for review" results. A person writes what they saw on each before Proceed. */
export function Points({ file, act, busy }: PartProps) {
  const [notes, setNotes] = useState<Record<string, string>>({});
  const locked = closed(file.case.status);
  if (!file.points?.length) return null;
  return (
    <Section title="Points to look at" note="Things that differ or are marked for review. Write a note on each one before recording Proceed.">
      <ul className="divide-y text-sm">
        {file.points.map((p) => (
          <li key={p.key} className="space-y-1 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={p.looked_at ? "good" : "watch"}>{p.looked_at ? "Looked at" : "Not looked at"}</Pill>
              <strong>{p.title}</strong>
              <span className="text-muted-foreground">{p.subject}</span>
            </div>
            {p.looked_at ? (
              <div className="text-xs text-muted-foreground">
                {p.looked_at.note} · {p.looked_at.by}, {day(p.looked_at.at)}
              </div>
            ) : locked ? null : (
              <div className="flex gap-2">
                <input
                  aria-label={`What you saw: ${p.title}`}
                  placeholder="What did you check, and what did you find?"
                  className={FIELD}
                  value={notes[p.key] ?? ""}
                  onChange={(e) => setNotes({ ...notes, [p.key]: e.target.value })}
                />
                <Button size="sm" variant="outline" disabled={busy || !notes[p.key]?.trim()} onClick={() => act("points", { key: p.key, note: notes[p.key] })}>
                  Save note
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** For a loan taken to pay off debts: which existing debts it clears. The server redoes the sums. */
export function DebtsPaidOff({ file, act, busy }: PartProps) {
  const [notes, setNotes] = useState<Record<string, string>>({});
  const locked = closed(file.case.status);
  if (!file.debts?.length) return null;
  const mark = async (key: string, paidOff: boolean) => {
    if (await act("debts", { key, paid_off: paidOff, note: notes[key] })) setNotes((n) => ({ ...n, [key]: "" }));
  };
  return (
    <Section title="Debts this loan pays off" note="This loan is for paying off debts. Mark the ones it will pay off and the sums below leave them out.">
      <ul className="divide-y text-sm">
        {file.debts.map((d) => (
          <li key={d.key} className="space-y-1 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={d.paid_off ? "good" : "plain"}>{d.paid_off ? "Paid off by this loan" : "Still counted"}</Pill>
              <strong>{d.label}</strong>
              <span className="text-muted-foreground">
                Owed {formatMoney(d.balance)} · {formatMoney(d.monthly_payment)} a month ({file.case.currency})
              </span>
            </div>
            {d.note ? <div className="text-xs text-muted-foreground">{d.note}</div> : null}
            {locked ? null : (
              <div className="flex gap-2">
                <input
                  aria-label={`Note for ${d.label}`}
                  placeholder="Why? For example: settlement letter seen"
                  className={FIELD}
                  value={notes[d.key] ?? ""}
                  onChange={(e) => setNotes({ ...notes, [d.key]: e.target.value })}
                />
                <Button size="sm" variant="outline" disabled={busy || !notes[d.key]?.trim()} onClick={() => mark(d.key, !d.paid_off)}>
                  {d.paid_off ? "Count it again" : "Mark as paid off"}
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}
