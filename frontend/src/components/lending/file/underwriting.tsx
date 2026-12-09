"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { formatMoney, humanize } from "@/lib/format";
import { LANE_LABEL, staffApi, type Comparison } from "@/lib/lending";
import { FIELD, Labelled, Pill, Section, closed, day } from "../parts";
import type { PartProps } from "../file-screen";
import { figureText, RULE_LABEL } from "./assessment";

const CHECKS: [string, string][] = [
  ["employer", "Employer confirmed"],
  ["sanctions_aml", "Sanctions and AML screening"],
  ["existing_exposure", "Existing borrowing with the bank"],
  ["other_income", "Proof of other income"],
];

export function Checks({ file, act, busy }: PartProps) {
  const [form, setForm] = useState({ kind: "employer", result: "clear", note: "", amount: "" });
  const locked = closed(file.case.status);
  const otherIncome = form.kind === "other_income";
  // Other income is only listed when the borrower declared some, or it was already recorded.
  const declared = Number(file.application?.answers.monthly_other_income ?? 0) > 0;
  const rows = CHECKS.filter(([kind]) => kind !== "other_income" || declared || file.checks.some((c) => c.kind === kind));
  return (
    <Section title="Checks a person records" note="The system does not do these. Record what you did and what you found.">
      <ul className="space-y-1 text-sm">
        {rows.map(([kind, label]) => {
          const latest = file.checks.filter((c) => c.kind === kind).at(-1);
          return (
            <li key={kind} className="flex flex-wrap items-center gap-2">
              <Pill tone={!latest ? "watch" : latest.result === "clear" ? "good" : "bad"}>{latest ? humanize(latest.result) : "Not recorded"}</Pill>
              {label}
              {latest ? (
                <span className="text-xs text-muted-foreground">
                  {latest.note} · {latest.by}, {day(latest.at)}
                  {latest.amount ? ` · ${formatMoney(latest.amount)}` : ""}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
      {locked ? null : (
        <form
          className="grid gap-2 sm:grid-cols-[1fr_1fr_2fr_1fr_auto] sm:items-end"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await act("checks", { ...form, amount: form.amount || null })) setForm({ ...form, note: "", amount: "" });
          }}
        >
          <Labelled label="Check">
            <select className={FIELD} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              {CHECKS.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </Labelled>
          <Labelled label="Found">
            <select className={FIELD} value={form.result} onChange={(e) => setForm({ ...form, result: e.target.value })}>
              <option value="clear">Clear</option>
              <option value="issue_found">Issue found</option>
            </select>
          </Labelled>
          <Labelled label="What you did">
            <input className={FIELD} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </Labelled>
          <Labelled label={otherIncome ? "Monthly amount proven" : "Amount (exposure)"}>
            <input className={FIELD} inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
          </Labelled>
          <Button type="submit" size="sm" disabled={busy || !form.note.trim() || (otherIncome && form.result === "clear" && !form.amount.trim())}>
            Record
          </Button>
        </form>
      )}
      {otherIncome && !locked ? (
        <p className="text-xs text-muted-foreground">Other income counts in the sums only after this is recorded as clear, with the monthly amount you saw proof of.</p>
      ) : null}
    </Section>
  );
}

export function Exceptions({ file, act, busy }: PartProps) {
  const [form, setForm] = useState({ rule_id: "", reason: "", compensating_factors: "" });
  const [returns, setReturns] = useState<Record<string, string>>({});
  const needed = file.assessment?.needs_exception ?? [];
  const locked = closed(file.case.status);
  const title = (id: string) => file.assessment?.rules.find((r) => r.rule_id === id)?.title ?? id;
  if (!needed.length && !file.exceptions.length) return null;
  return (
    <Section title="Policy exceptions" note="One person raises an exception; a different person reviews it. A prohibited result cannot have one.">
      {file.exceptions.map((x) => (
        <div key={x.id} className="space-y-1 rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <strong>{title(x.rule_id)}</strong>
            <Pill tone={x.status === "reviewed" ? "good" : "watch"}>{humanize(x.status)}</Pill>
          </div>
          <p>{x.reason}</p>
          <p className="text-muted-foreground">In its favour: {x.compensating_factors}</p>
          <p className="text-xs text-muted-foreground">
            Raised by {x.raised_by}
            {x.reviewed_by ? ` · reviewed by ${x.reviewed_by}` : ""}
            {x.return_reason ? ` · returned: ${x.return_reason}` : ""}
          </p>
          {x.status === "raised" && !locked ? (
            x.mine ? (
              <p className="text-xs">Waiting for a different person to review it.</p>
            ) : (
              <div className="flex flex-wrap gap-2">
                <Button size="sm" disabled={busy} onClick={() => act(`exceptions/${x.id}/review`, {})}>
                  I have reviewed it
                </Button>
                <input aria-label="Reason for returning it" placeholder="Reason for returning" className="rounded-md border px-2 text-xs" value={returns[x.id] ?? ""} onChange={(e) => setReturns({ ...returns, [x.id]: e.target.value })} />
                <Button size="sm" variant="outline" disabled={busy || !returns[x.id]?.trim()} onClick={() => act(`exceptions/${x.id}/review`, { returned: true, reason: returns[x.id] })}>
                  Return it
                </Button>
              </div>
            )
          ) : null}
        </div>
      ))}
      {needed.length && !locked ? (
        <form
          className="grid gap-2 sm:grid-cols-[1fr_2fr_2fr_auto] sm:items-end"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await act("exceptions", form)) setForm({ rule_id: "", reason: "", compensating_factors: "" });
          }}
        >
          <Labelled label="Rule">
            <select className={FIELD} value={form.rule_id} onChange={(e) => setForm({ ...form, rule_id: e.target.value })}>
              <option value="">Choose…</option>
              {needed.map((id) => (
                <option key={id} value={id}>
                  {title(id)}
                </option>
              ))}
            </select>
          </Labelled>
          <Labelled label="Why an exception">
            <input className={FIELD} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
          </Labelled>
          <Labelled label="What is in its favour">
            <input className={FIELD} value={form.compensating_factors} onChange={(e) => setForm({ ...form, compensating_factors: e.target.value })} />
          </Labelled>
          <Button type="submit" size="sm" disabled={busy || !form.rule_id || !form.reason.trim() || !form.compensating_factors.trim()}>
            Raise
          </Button>
        </form>
      ) : null}
    </Section>
  );
}

export function RevisedTerms({ file, act, busy, onError }: PartProps & { onError: (message: string) => void }) {
  const [form, setForm] = useState({ amount: "", term_months: "" });
  const [compared, setCompared] = useState<Comparison | null>(null);
  const open = file.proposals.find((p) => p.status === "sent");
  const locked = closed(file.case.status);
  const body = () => ({ amount: form.amount, term_months: Number(form.term_months) });

  const compare = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      setCompared(await staffApi.simulate(file.case.id, body()));
    } catch (err) {
      setCompared(null);
      onError(err instanceof Error ? err.message : "The comparison did not work.");
    }
  };

  return (
    <Section title="Revised terms" note="Try another amount or term. What the borrower asked for is never changed, and their answer is not the outcome.">
      {file.proposals.map((p) => (
        <p key={p.at} className="text-sm">
          {formatMoney(p.amount)} over {p.term_months} months at {p.annual_rate}% · {formatMoney(p.instalment)} a month ·{" "}
          <Pill tone={p.status === "accepted" ? "good" : "plain"}>{humanize(p.status)}</Pill>
          {p.inputs_changed ? <Pill tone="watch">The file changed since</Pill> : null}
          <span className="text-xs text-muted-foreground"> · sent by {p.sent_by}, {day(p.at)}</span>
        </p>
      ))}
      {open && !locked ? (
        <Button size="sm" variant="outline" disabled={busy} onClick={() => act("terms/withdraw")}>
          Withdraw the open terms
        </Button>
      ) : null}
      {!open && !locked ? (
        <form className="flex flex-wrap items-end gap-2" onSubmit={compare}>
          <Labelled label="Amount (BBD)">
            <input className={FIELD} inputMode="decimal" value={form.amount} onChange={(e) => (setForm({ ...form, amount: e.target.value }), setCompared(null))} />
          </Labelled>
          <Labelled label="Months">
            <input className={FIELD} type="number" min={1} value={form.term_months} onChange={(e) => (setForm({ ...form, term_months: e.target.value }), setCompared(null))} />
          </Labelled>
          <Button type="submit" size="sm" disabled={!form.amount || !form.term_months}>
            Compare
          </Button>
        </form>
      ) : null}
      {compared ? (
        <>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th className="py-1" />
                <th>Current terms</th>
                <th>Proposed</th>
              </tr>
            </thead>
            <tbody>
              <Pair label="Amount (BBD)" a={formatMoney(compared.current.amount)} b={formatMoney(compared.proposed.amount)} />
              <Pair label="Months" a={String(compared.current.term_months)} b={String(compared.proposed.term_months)} />
              <Pair label="Policy checks" a={LANE_LABEL[compared.current.lane]} b={LANE_LABEL[compared.proposed.lane]} />
              {compared.proposed.figures.map((f) => {
                const before = compared.current.figures.find((x) => x.name === f.name);
                return <Pair key={f.name} label={humanize(f.name)} a={before ? figureText(before) : "—"} b={figureText(f)} />;
              })}
              {compared.proposed.rules.map((r) => {
                const before = compared.current.rules.find((x) => x.rule_id === r.rule_id);
                return <Pair key={r.rule_id} label={r.title} a={before ? RULE_LABEL[before.status][0] : "—"} b={RULE_LABEL[r.status][0]} />;
              })}
            </tbody>
          </table>
          {compared.blockers.length ? (
            <ul className="list-disc pl-5 text-sm text-danger">
              {compared.blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          ) : null}
          <Button
            size="sm"
            disabled={busy || compared.blockers.length > 0}
            onClick={async () => {
              if (await act("terms/send", body())) setCompared(null);
            }}
          >
            Send these terms to the borrower
          </Button>
        </>
      ) : null}
    </Section>
  );
}

function Pair({ label, a, b }: { label: string; a: string; b: string }) {
  return (
    <tr className="border-b last:border-0">
      <td className="py-1 text-muted-foreground">{label}</td>
      <td>{a}</td>
      <td className={a === b ? "" : "font-semibold"}>{b}</td>
    </tr>
  );
}
