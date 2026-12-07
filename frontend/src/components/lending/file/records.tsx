"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { humanize } from "@/lib/format";
import { FIELD, Labelled, Pill, Section, day } from "../parts";
import type { PartProps } from "../file-screen";

export function Memo({ file, act, busy }: PartProps) {
  const [note, setNote] = useState("");
  const report = file.report;
  const locked = file.case.status === "outcome_recorded";
  const narrative = report?.sections.narrative;
  return (
    <Section title="Credit memo" note="Figures and rule results come from code. The wording is drafted by a model and checked. Signing off records that you reviewed it.">
      {report ? (
        <>
          <p className="text-sm">
            Version {report.version} <Pill tone={report.status === "signed_off" ? "good" : "plain"}>{humanize(report.status)}</Pill>{" "}
            {report.current ? null : <Pill tone="watch">The file has changed. Draft it again.</Pill>}
          </p>
          {narrative ? (
            <div className="space-y-2 text-sm">
              <p>{narrative.summary}</p>
              {(
                [
                  ["Supported by the file", narrative.strengths],
                  ["To review", narrative.points_to_review],
                  ["Could ask the borrower", narrative.questions],
                ] as const
              ).map(([title, items]) =>
                items.length ? (
                  <div key={title}>
                    <div className="text-xs font-semibold text-muted-foreground">{title}</div>
                    <ul className="list-disc pl-5">
                      {items.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </div>
                ) : null,
              )}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No written narrative for this version. The figures and checks above are the memo.</p>
          )}
          {report.sign_offs.map((s) => (
            <p key={s.at} className="text-xs text-muted-foreground">
              {humanize(s.stage)} sign-off by {s.by}: {humanize(s.outcome)}, {day(s.at)}
              {s.note ? ` · ${s.note}` : ""}
            </p>
          ))}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">No memo yet.</p>
      )}
      {locked ? null : (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" disabled={busy} onClick={() => act("memo")}>
            {report ? "Draft again" : "Draft the memo"}
          </Button>
          {report && report.status !== "signed_off" && report.current ? (
            <>
              <Button size="sm" disabled={busy} onClick={() => act("memo/sign-off", { note: note || null })}>
                Sign off
              </Button>
              <input aria-label="Sign-off note" placeholder="Note (needed to return)" className="rounded-md border px-2 py-1 text-xs" value={note} onChange={(e) => setNote(e.target.value)} />
              {report.status === "in_review" ? (
                <Button size="sm" variant="outline" disabled={busy || !note.trim()} onClick={() => act("memo/sign-off", { returned: true, note })}>
                  Return it
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
      )}
    </Section>
  );
}

export function Contact({ file, act, busy }: PartProps) {
  const [request, setRequest] = useState("");
  const [message, setMessage] = useState("");
  const locked = file.case.status === "outcome_recorded";
  return (
    <Section title="Contact with the borrower" note="They see only what you write here.">
      {file.request ? (
        <div className="rounded-lg border p-3 text-sm">
          <div className="text-xs text-muted-foreground">Waiting for the borrower</div>
          <p>{file.request}</p>
          <Button size="sm" variant="outline" className="mt-2" disabled={busy} onClick={() => act("information-request/cancel")}>
            Cancel the request
          </Button>
        </div>
      ) : null}
      {file.messages.map((m) => (
        <p key={m.at} className="text-sm">
          <span className="text-xs text-muted-foreground">{day(m.at)} </span>
          {m.body}
        </p>
      ))}
      {locked ? null : (
        <>
          {file.request ? null : (
            <div className="flex gap-2">
              <input aria-label="What you need from the borrower" placeholder="Ask for something" className={FIELD} value={request} onChange={(e) => setRequest(e.target.value)} />
              <Button size="sm" disabled={busy || !request.trim()} onClick={async () => (await act("information-request", { text: request })) && setRequest("")}>
                Send request
              </Button>
            </div>
          )}
          <div className="flex gap-2">
            <input aria-label="A message to the borrower" placeholder="Write a message" className={FIELD} value={message} onChange={(e) => setMessage(e.target.value)} />
            <Button size="sm" variant="outline" disabled={busy || !message.trim()} onClick={async () => (await act("messages", { text: message })) && setMessage("")}>
              Release message
            </Button>
          </div>
        </>
      )}
    </Section>
  );
}

const OUTCOMES: [string, string][] = [
  ["proceed", "Proceed"],
  ["do_not_proceed", "Do not proceed"],
  ["refer", "Refer"],
];

export function Outcomes({ file, act, busy }: PartProps) {
  const [outcome, setOutcome] = useState("");
  const [reasons, setReasons] = useState("");
  const [reopen, setReopen] = useState("");
  const locked = file.case.status === "outcome_recorded";
  const blockers = file.outcome_blockers[outcome] ?? [];
  return (
    <Section title="Outcome" note="A person records the outcome, after signing off the current memo or report. The system never suggests one.">
      {file.outcomes.map((o) => (
        <p key={o.at} className="text-sm">
          <Pill>{humanize(o.outcome)}</Pill> {o.reasons} <span className="text-xs text-muted-foreground">· {o.by}, {day(o.at)}</span>
        </p>
      ))}
      {locked ? (
        <div className="flex gap-2">
          <input aria-label="Why the file is reopened" placeholder="Why reopen it?" className={FIELD} value={reopen} onChange={(e) => setReopen(e.target.value)} />
          <Button size="sm" variant="outline" disabled={busy || !reopen.trim()} onClick={async () => (await act("reopen", { text: reopen })) && setReopen("")}>
            Reopen
          </Button>
        </div>
      ) : (
        <>
          <div className="grid gap-2 sm:grid-cols-[1fr_3fr_auto] sm:items-end">
            <Labelled label="Outcome">
              <select className={FIELD} value={outcome} onChange={(e) => setOutcome(e.target.value)}>
                <option value="">Choose…</option>
                {OUTCOMES.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </Labelled>
            <Labelled label="Your reasons">
              <input className={FIELD} value={reasons} onChange={(e) => setReasons(e.target.value)} />
            </Labelled>
            <Button size="sm" disabled={busy || !outcome || !reasons.trim() || blockers.length > 0} onClick={async () => (await act("outcome", { outcome, reasons })) && setReasons("")}>
              Record
            </Button>
          </div>
          {blockers.length ? (
            <ul className="list-disc pl-5 text-sm text-muted-foreground">
              {blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          ) : null}
        </>
      )}
    </Section>
  );
}

export function LoanMatch({ file, act, busy }: PartProps) {
  const [number, setNumber] = useState("");
  const match = file.loan_match;
  if (file.case.source !== "borrower") return null;
  return (
    <Section title="Which loan is this?" note="The borrower is not told whether their details matched. Nothing is attached until you confirm.">
      {match ? (
        <p className="text-sm">
          Given: loan {match.loan_number}, born {match.date_of_birth}, ZIP {match.postal_code}.{" "}
          {match.status === "confirmed" ? (
            <Pill tone="good">Confirmed</Pill>
          ) : match.matched_name ? (
            <Pill tone="watch">Matches {match.matched_name}&apos;s loan</Pill>
          ) : (
            <Pill tone="watch">No loan matches these details</Pill>
          )}
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">The borrower has not given loan details yet.</p>
      )}
      {match?.status !== "confirmed" ? (
        <div className="flex flex-wrap items-center gap-2">
          {match?.matched_name ? (
            <Button size="sm" disabled={busy} onClick={() => act("loan-match/confirm", {})}>
              Confirm and start the pipeline
            </Button>
          ) : null}
          <input aria-label="Loan number to link by hand" placeholder="Loan number" className="rounded-md border px-2 py-1 text-sm" value={number} onChange={(e) => setNumber(e.target.value)} />
          <Button size="sm" variant="outline" disabled={busy || !number.trim()} onClick={() => act("loan-match/confirm", { loan_number: number })}>
            Link by hand
          </Button>
        </div>
      ) : null}
    </Section>
  );
}
