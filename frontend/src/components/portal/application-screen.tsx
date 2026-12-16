"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { FIELD, Labelled, Pill, Section, day, useLoad } from "@/components/lending/parts";
import { formatMoney, humanize } from "@/lib/format";
import { portalApi, type Answers, type BorrowerApplication, type PortalOptions } from "@/lib/lending";
import { DEBT_KINDS, PURPOSES, QUESTIONS, type Question } from "./questions";

interface Debt {
  kind: string;
  balance: string;
  monthly_payment: string;
}

function Control({ q, value, onChange, disabled }: { q: Question; value: unknown; onChange: (v: unknown) => void; disabled: boolean }) {
  const text = value === null || value === undefined ? "" : String(value);
  if (q.type === "yesno" || q.type === "choice") {
    const options: [string, string][] = q.type === "yesno" ? [["true", "Yes"], ["false", "No"]] : q.options!;
    return (
      <select className={FIELD} value={text} disabled={disabled} onChange={(e) => onChange(q.type === "yesno" && e.target.value ? e.target.value === "true" : e.target.value)}>
        <option value="">Choose…</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    );
  }
  if (q.type === "long") {
    return <textarea className={FIELD} rows={3} value={text} disabled={disabled} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <input
      className={FIELD}
      type={q.type === "date" ? "date" : q.type === "number" ? "number" : "text"}
      inputMode={q.type === "money" ? "decimal" : undefined}
      min={q.type === "number" ? 1 : undefined}
      value={text}
      disabled={disabled}
      onChange={(e) => onChange(q.type === "number" && e.target.value ? Number(e.target.value) : e.target.value)}
    />
  );
}

const REFRESH_MS = 4000;

/** One application: the form, the documents, the status and anything the team has sent. */
export function ApplicationScreen({ caseId }: { caseId: string }) {
  const load = useCallback(() => portalApi.get(caseId), [caseId]);
  const { data, setData, error, setError, reload } = useLoad<BorrowerApplication>(load);
  const [options, setOptions] = useState<PortalOptions | null>(null);
  const [answers, setAnswers] = useState<Answers>({});
  const [terms, setTerms] = useState({ amount: "", term_months: "", purpose: "" });
  const [agreed, setAgreed] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [filled, setFilled] = useState(false);
  const [sendAnyway, setSendAnyway] = useState(false);
  const reading = data?.documents.some((d) => d.state === "reading") ?? false;

  // While a file is being read, look again by itself so nobody has to press refresh.
  useEffect(() => {
    if (!reading) return;
    const timer = setInterval(reload, REFRESH_MS);
    return () => clearInterval(timer);
  }, [reading, reload]);

  useEffect(() => {
    portalApi.options().then(setOptions).catch(() => {});
  }, []);
  // Fill the form once. Later reloads (after an upload) must not wipe what is being typed.
  useEffect(() => {
    if (!data || filled) return;
    setAnswers(data.answers);
    setTerms({ amount: data.amount ?? "", term_months: data.term_months?.toString() ?? "", purpose: data.purpose ?? "" });
    setFilled(true);
  }, [data, filled]);

  const run = async (action: () => Promise<BorrowerApplication>) => {
    setBusy(true);
    setError(null);
    try {
      setData(await action());
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return error ? <ErrorNotice message={error} onRetry={reload} /> : <p className="text-sm text-muted-foreground">Loading…</p>;
  }

  const draft = data.status === "draft";
  const canUpload = draft || data.status === "more_information_needed" || (data.kind === "hardship" && data.status !== "outcome_recorded");
  const debts = (answers.debts as Debt[] | undefined) ?? [];
  // What a file can be said to be: the kinds this application asks for.
  const kinds = data.still_needed.flatMap((n) => n.types);
  const setDebts = (next: Debt[]) => setAnswers((a) => ({ ...a, debts: next }));

  const save = () =>
    portalApi.save(caseId, {
      answers,
      amount: terms.amount || null,
      term_months: terms.term_months ? Number(terms.term_months) : null,
      purpose: terms.purpose || null,
    });

  const submit = () =>
    run(async () => {
      await save();
      if (agreed.length) await portalApi.consent(caseId, agreed);
      return portalApi.submit(caseId, sendAnyway);
    });

  const upload = (file: File | undefined, replaces?: string) => {
    if (file) run(() => portalApi.upload(caseId, file, replaces));
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <Link href="/apply" className="text-xs text-teal underline">
            All applications
          </Link>
          <h1 className="text-2xl">
            {data.label} · {data.case_ref}
          </h1>
        </div>
        <Pill>{data.status_label}</Pill>
      </div>
      {error ? <ErrorNotice message={error} /> : null}

      {data.request ? (
        <Section title="We need something from you">
          <p className="text-sm">{data.request}</p>
          <Button size="sm" disabled={busy} onClick={() => run(() => portalApi.requestAnswered(caseId))}>
            I have sent it
          </Button>
        </Section>
      ) : null}

      {data.revised_terms ? (
        <Section title="Revised terms" note={data.revised_terms.note}>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th />
                <th>You asked for</th>
                <th>Revised</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="py-1">Amount ({data.currency})</td>
                <td>{formatMoney(data.revised_terms.requested.amount)}</td>
                <td>{formatMoney(data.revised_terms.revised.amount)}</td>
              </tr>
              <tr>
                <td className="py-1">Months</td>
                <td>{data.revised_terms.requested.term_months}</td>
                <td>{data.revised_terms.revised.term_months}</td>
              </tr>
              <tr>
                <td className="py-1">Yearly rate</td>
                <td />
                <td>{data.revised_terms.revised.annual_rate}%</td>
              </tr>
              <tr>
                <td className="py-1">Monthly payment</td>
                <td />
                <td>{formatMoney(data.revised_terms.revised.instalment)}</td>
              </tr>
              <tr>
                <td className="py-1">Total to repay</td>
                <td />
                <td>{formatMoney(data.revised_terms.revised.total_repayable)}</td>
              </tr>
            </tbody>
          </table>
          {data.revised_terms.answer_by ? (
            <p className="text-sm">Please answer by {data.revised_terms.answer_by}. After that day these terms lapse.</p>
          ) : null}
          <div className="flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => run(() => portalApi.respond(caseId, true))}>
              Accept these terms
            </Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => portalApi.respond(caseId, false))}>
              Do not accept
            </Button>
          </div>
        </Section>
      ) : null}

      {data.messages.length || data.letters.length ? (
        <Section title="Messages from our team">
          {[...data.messages, ...data.letters]
            .sort((a, b) => a.at.localeCompare(b.at))
            .map((m) => (
              <div key={`${m.at}-${m.body.slice(0, 20)}`} className="rounded-lg border p-3">
                <div className="text-xs text-muted-foreground">{day(m.at)}</div>
                <p className="mt-1 text-sm whitespace-pre-wrap">{m.body}</p>
              </div>
            ))}
        </Section>
      ) : null}

      <Section title="Your details" note={draft ? "Use made-up information only. This is a demonstration." : "Submitted. These can no longer be changed."}>
        <div className="grid gap-3 sm:grid-cols-2">
          {data.kind !== "hardship" ? (
            <>
              <Labelled label={`Loan amount (${data.currency})`}>
                <input className={FIELD} inputMode="decimal" value={terms.amount} disabled={!draft} onChange={(e) => setTerms({ ...terms, amount: e.target.value })} />
              </Labelled>
              <Labelled label="Repay over (months)">
                <input className={FIELD} type="number" min={1} value={terms.term_months} disabled={!draft} onChange={(e) => setTerms({ ...terms, term_months: e.target.value })} />
              </Labelled>
              <Labelled label="What is it for?">
                <select className={FIELD} value={terms.purpose} disabled={!draft} onChange={(e) => setTerms({ ...terms, purpose: e.target.value })}>
                  <option value="">Choose…</option>
                  {PURPOSES[data.kind].map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </Labelled>
            </>
          ) : null}
          {QUESTIONS[data.kind].map((q) => (
            <Labelled key={q.name} label={q.optional ? `${q.label} (optional)` : q.label} className={q.type === "long" ? "sm:col-span-2" : undefined}>
              <Control q={q} value={answers[q.name]} disabled={!draft} onChange={(v) => setAnswers((a) => ({ ...a, [q.name]: v }))} />
            </Labelled>
          ))}
        </div>

        {data.kind === "personal_loan" ? (
          <div className="space-y-2">
            <div className="text-xs font-semibold text-muted-foreground">Debts you are paying now</div>
            {debts.map((d, i) => (
              <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] gap-2">
                <select aria-label="Kind of debt" className={FIELD} value={d.kind} disabled={!draft} onChange={(e) => setDebts(debts.map((x, j) => (j === i ? { ...x, kind: e.target.value } : x)))}>
                  {DEBT_KINDS.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
                <input aria-label="Amount still owed" className={FIELD} placeholder="Still owed" value={d.balance} disabled={!draft} onChange={(e) => setDebts(debts.map((x, j) => (j === i ? { ...x, balance: e.target.value } : x)))} />
                <input aria-label="Monthly payment" className={FIELD} placeholder="Each month" value={d.monthly_payment} disabled={!draft} onChange={(e) => setDebts(debts.map((x, j) => (j === i ? { ...x, monthly_payment: e.target.value } : x)))} />
                {draft ? (
                  <Button size="sm" variant="outline" onClick={() => setDebts(debts.filter((_, j) => j !== i))}>
                    Remove
                  </Button>
                ) : null}
              </div>
            ))}
            {draft ? (
              <Button size="sm" variant="outline" onClick={() => setDebts([...debts, { kind: "credit_card", balance: "", monthly_payment: "" }])}>
                Add a debt
              </Button>
            ) : null}
          </div>
        ) : null}

        {draft ? (
          <Button variant="outline" disabled={busy} onClick={() => run(save)}>
            Save
          </Button>
        ) : null}
      </Section>

      <Section title="Documents" note="PDF, PNG or JPEG. A file you replace is kept but no longer used.">
        <ul className="space-y-1 text-sm">
          {data.still_needed.map((n) => (
            <li key={n.key} className="flex items-center gap-2">
              <Pill tone={n.provided ? "good" : "watch"}>{n.provided ? "Received" : "Still needed"}</Pill>
              {n.label}
            </li>
          ))}
        </ul>
        {data.documents.length ? (
          <ul className="divide-y text-sm">
            {data.documents.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  {d.file_name} <span className="text-muted-foreground">· {d.type ? humanize(d.type) : "Not yet known"} · {d.status_label}</span>
                  {d.message && d.state !== "accepted" ? (
                    <span className={d.state === "unreadable" || d.state === "type_needed" ? "block text-xs font-semibold text-navy" : "block text-xs text-muted-foreground"}>
                      {d.message}
                    </span>
                  ) : null}
                  {canUpload && (d.state === "type_needed" || d.state === "not_needed") ? (
                    <select
                      aria-label={`What is ${d.file_name}?`}
                      className="mt-1 block rounded-md border px-2 py-0.5 text-xs"
                      disabled={busy}
                      value=""
                      onChange={(e) => e.target.value && run(() => portalApi.setType(caseId, d.id, e.target.value))}
                    >
                      <option value="">Choose what it is…</option>
                      {kinds.map((k) => (
                        <option key={k} value={k}>{humanize(k)}</option>
                      ))}
                    </select>
                  ) : null}
                </span>
                {canUpload ? (
                  <label className="cursor-pointer text-xs font-semibold text-teal underline">
                    Replace
                    <input type="file" className="sr-only" accept=".pdf,.png,.jpg,.jpeg" aria-label={`Replace ${d.file_name}`} onChange={(e) => upload(e.target.files?.[0], d.id)} />
                  </label>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        {canUpload ? (
          <input
            type="file"
            aria-label="Add a document"
            accept=".pdf,.png,.jpg,.jpeg"
            disabled={busy}
            className="text-sm"
            onChange={(e) => {
              upload(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        ) : null}
        <Button size="sm" variant="outline" onClick={reload}>
          Refresh status
        </Button>
      </Section>

      {draft ? (
        <Section title="Send it to us">
          {options?.consents.map((c) => {
            const given = data.consents_given.includes(c.key);
            return (
              <label key={c.key} className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={given || agreed.includes(c.key)}
                  disabled={given}
                  onChange={(e) => setAgreed(e.target.checked ? [...agreed, c.key] : agreed.filter((k) => k !== c.key))}
                />
                {c.wording}
              </label>
            );
          })}
          {data.missing_to_submit.length ? (
            <p className="text-xs text-muted-foreground">Still needed (as last saved): {data.missing_to_submit.join(", ")}.</p>
          ) : null}
          {data.warnings.length ? (
            <div className="space-y-2 rounded-lg border border-gold/50 bg-gold/10 p-3 text-sm text-navy">
              <p className="font-semibold">Please check these before you send</p>
              <ul className="list-disc pl-5">
                {data.warnings.map((w) => (
                  <li key={w.key}>{w.message}</li>
                ))}
              </ul>
              <label className="flex items-start gap-2">
                <input type="checkbox" className="mt-1" checked={sendAnyway} onChange={(e) => setSendAnyway(e.target.checked)} />
                Send anyway; the team will check.
              </label>
            </div>
          ) : null}
          <Button disabled={busy || (data.warnings.length > 0 && !sendAnyway)} onClick={submit}>
            Submit
          </Button>
        </Section>
      ) : null}

      {data.can_withdraw ? (
        <Section title="Withdraw this application" note="Use this if you no longer want the loan.">
          {withdrawing ? (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span>Withdraw {data.case_ref}? This cannot be undone. You can start a new application afterwards.</span>
              <Button
                size="sm"
                disabled={busy}
                onClick={async () => {
                  await run(() => portalApi.withdraw(caseId));
                  setWithdrawing(false);
                }}
              >
                Yes, withdraw it
              </Button>
              <Button size="sm" variant="outline" disabled={busy} onClick={() => setWithdrawing(false)}>
                Keep it
              </Button>
            </div>
          ) : (
            <Button size="sm" variant="outline" onClick={() => setWithdrawing(true)}>
              Withdraw application
            </Button>
          )}
        </Section>
      ) : null}
    </div>
  );
}
