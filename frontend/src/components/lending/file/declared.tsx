"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { DEBT_KINDS, QUESTIONS, type Question } from "@/components/portal/questions";
import { formatMoney, humanize } from "@/lib/format";
import { FIELD, Labelled, Section, closed, day } from "../parts";
import type { PartProps } from "../file-screen";

interface Debt {
  kind: string;
  balance: string;
  monthly_payment: string;
}

const EMPTY_DEBT: Debt = { kind: "credit_card", balance: "", monthly_payment: "" };

function show(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) {
    if (!value.length) return "None";
    return value
      .map((item) => Object.entries(item as Record<string, unknown>).map(([k, v]) => `${humanize(k)} ${String(v)}`).join(", "))
      .join("; ");
  }
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3 border-b py-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right">{value}</dd>
    </div>
  );
}

function NewValue({ question, value, onChange }: { question: Question; value: string; onChange: (v: string) => void }) {
  if (question.type === "yesno" || question.type === "choice") {
    const options: [string, string][] = question.type === "yesno" ? [["true", "Yes"], ["false", "No"]] : question.options!;
    return (
      <select className={FIELD} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      className={FIELD}
      type={question.type === "date" ? "date" : question.type === "number" ? "number" : "text"}
      inputMode={question.type === "money" ? "decimal" : undefined}
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

/** Staff correct one answer at a time. The borrower's own answer is kept in the history. */
function Correct({ file, act, busy }: PartProps) {
  const [field, setField] = useState("");
  const [value, setValue] = useState("");
  const [debts, setDebts] = useState<Debt[]>([]);
  const [reason, setReason] = useState("");
  const question = QUESTIONS.personal_loan.find((q) => q.name === field);
  const isDebts = field === "debts";
  const ready = isDebts ? debts.every((d) => d.balance && d.monthly_payment) : value !== "";

  const pick = (name: string) => {
    setField(name);
    setValue("");
    setDebts(name === "debts" ? ((file.application?.answers.debts as Debt[] | undefined) ?? []) : []);
  };
  const edit = (index: number, change: Partial<Debt>) => setDebts(debts.map((d, i) => (i === index ? { ...d, ...change } : d)));

  const save = async () => {
    const typed = isDebts ? debts : question?.type === "yesno" ? value === "true" : question?.type === "number" ? Number(value) : value;
    if (await act("answers", { changes: { [field]: typed }, reason })) {
      pick("");
      setReason("");
    }
  };

  return (
    <div className="space-y-2 rounded-lg border p-3">
      <div className="text-sm font-semibold text-navy">Correct an answer</div>
      <p className="text-xs text-muted-foreground">The borrower&apos;s own answer is kept. The amount and months they asked for cannot be changed here.</p>
      <div className="grid gap-2 sm:grid-cols-2">
        <Labelled label="Which answer">
          <select className={FIELD} value={field} onChange={(e) => pick(e.target.value)}>
            <option value="">Choose…</option>
            {[...QUESTIONS.personal_loan.map((q) => q.name), "debts"].map((name) => (
              <option key={name} value={name}>
                {humanize(name)}
              </option>
            ))}
          </select>
        </Labelled>
        {question ? (
          <Labelled label="Correct value">
            <NewValue question={question} value={value} onChange={setValue} />
          </Labelled>
        ) : null}
      </div>
      {isDebts ? (
        <div className="space-y-1">
          {debts.map((d, i) => (
            <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] gap-2">
              <select aria-label="Kind of debt" className={FIELD} value={d.kind} onChange={(e) => edit(i, { kind: e.target.value })}>
                {DEBT_KINDS.map(([v]) => (
                  <option key={v} value={v}>
                    {humanize(v)}
                  </option>
                ))}
              </select>
              <input aria-label="Amount still owed" placeholder="Still owed" className={FIELD} inputMode="decimal" value={d.balance} onChange={(e) => edit(i, { balance: e.target.value })} />
              <input aria-label="Monthly payment" placeholder="Each month" className={FIELD} inputMode="decimal" value={d.monthly_payment} onChange={(e) => edit(i, { monthly_payment: e.target.value })} />
              <Button size="sm" variant="outline" onClick={() => setDebts(debts.filter((_, j) => j !== i))}>
                Remove
              </Button>
            </div>
          ))}
          <Button size="sm" variant="outline" onClick={() => setDebts([...debts, { ...EMPTY_DEBT }])}>
            Add a debt
          </Button>
        </div>
      ) : null}
      {field ? (
        <div className="flex flex-wrap items-end gap-2">
          <Labelled label="Why you are changing it" className="grow">
            <input className={FIELD} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Labelled>
          <Button size="sm" disabled={busy || !ready || !reason.trim()} onClick={save}>
            Save correction
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/** The borrower's answers as they now stand, what staff changed in them, and a way to correct one. */
export function Declared({ file, act, busy }: PartProps) {
  const application = file.application;
  if (!application) return null;
  const correctable = file.case.product === "personal_loan" && Boolean(application.submitted_at) && !closed(file.case.status);
  return (
    <Section title="What the borrower told us" note={application.submitted_at ? `Submitted ${day(application.submitted_at)}` : "Not submitted yet"}>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {application.amount ? <Row label={`Amount (${file.case.currency})`} value={formatMoney(application.amount)} /> : null}
        {application.term_months ? <Row label="Months" value={String(application.term_months)} /> : null}
        {application.purpose ? <Row label="Purpose" value={humanize(application.purpose)} /> : null}
        {Object.entries(application.answers).map(([key, value]) => (
          <Row key={key} label={humanize(key)} value={show(value)} />
        ))}
      </dl>
      {file.corrections?.length ? (
        <div className="text-sm">
          <div className="font-semibold text-navy">Corrections made by staff</div>
          <ul className="divide-y">
            {file.corrections.map((c) => (
              <li key={c.at} className="py-1">
                {c.changes.map((change) => (
                  <div key={change.field}>
                    {humanize(change.field)}: {show(change.before)} → {show(change.after)}
                  </div>
                ))}
                <div className="text-xs text-muted-foreground">
                  {c.reason} · {c.by}, {day(c.at)}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {correctable ? <Correct file={file} act={act} busy={busy} /> : null}
    </Section>
  );
}
