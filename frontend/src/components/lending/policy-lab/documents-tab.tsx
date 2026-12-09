"use client";

import { useCallback, useEffect, useState } from "react";
import { Pill, Section, day } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { policyLab, type ExtractedRule, type PolicyDocument, type PolicyDocumentSummary } from "@/lib/policy-lab";
import { Grid, SELECT, message, useAction, usePoll } from "./shared";

const STATUS: Record<ExtractedRule["status"], [string, string]> = {
  matches: ["good", "Matches today"],
  differs: ["watch", "Differs from today"],
  conflicting: ["bad", "Conflicting values"],
  unclear: ["watch", "Unclear"],
  not_executable: ["plain", "Not an executable rule"],
};
const FLAG: Record<string, string> = {
  quote_not_found: "quote not found in the file",
  value_not_in_quote: "value not in the quote",
  stated_more_than_once: "stated in more than one place",
};
const waiting = (status?: string) => status === "queued" || status === "running";

export function DocumentsTab({ onProposed }: { onProposed: (proposalId: string) => void }) {
  const [items, setItems] = useState<PolicyDocumentSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [document, setDocument] = useState<PolicyDocument | null>(null);
  const [locked, setLocked] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const action = useAction();

  const load = useCallback(() => {
    policyLab.documents().then((r) => setItems(r.items)).catch((e) => setError(message(e)));
    if (selected) policyLab.document(selected).then(setDocument).catch((e) => setError(message(e)));
  }, [selected]);
  useEffect(() => {
    setDocument(null);
    setLocked([]);
    load();
  }, [load]);
  usePoll(waiting(document?.status), load);

  return (
    <div className="space-y-4">
      {error ? <ErrorNotice message={error} onRetry={load} /> : null}
      {action.error ? <ErrorNotice message={action.error} /> : null}
      <Section title="Policy documents" note="Upload a PDF with text. The AI reads rules from it; code checks each quote and value; you confirm them.">
        <label className="text-sm">
          <span className="mr-2 font-semibold">Upload a policy PDF</span>
          <input
            type="file"
            accept="application/pdf"
            disabled={action.busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) action.run(async () => setSelected((await policyLab.uploadDocument(file)).id));
            }}
          />
        </label>
        {items.length ? (
          <Grid
            label="Policy documents"
            head={["File", "Uploaded", "State"]}
            rows={items.map((d) => [
              <button key="f" type="button" className="text-teal underline" onClick={() => setSelected(d.id)}>{d.file_name}</button>,
              day(d.at),
              d.status === "done" ? "Read" : d.status === "failed" ? "Could not be read" : "Reading…",
            ])}
          />
        ) : null}
      </Section>
      {document ? (
        <>
          <Section title={`Rules read from ${document.file_name}`}>
            {waiting(document.status) ? <p className="text-sm text-muted-foreground">Reading the document… this can take a few minutes.</p> : null}
            {document.error ? <ErrorNotice message={document.error} /> : null}
            {document.rules.map((rule) => (
              <Rule
                key={rule.id}
                rule={rule}
                busy={action.busy}
                onReview={(body) => action.run(async () => setDocument(await policyLab.reviewRule(document.id, rule.id, body)))}
              />
            ))}
            {document.status === "done" ? (
              <Button
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    const made = await policyLab.documentChallenger(document.id);
                    setLocked(made.locked);
                    if (!made.locked.length) onProposed(made.proposal.id);
                  })
                }
              >
                Make a proposed change from confirmed differences
              </Button>
            ) : null}
            {locked.length ? (
              <p className="text-sm">
                Drafted. These confirmed values are mandatory and were left out, for the policy owner: {locked.join(", ")}. See the Reviews tab.
              </p>
            ) : null}
          </Section>
          {document.missing.length ? (
            <Section title="Not found in this document">
              <p className="text-sm">{document.missing.map((m) => `${m.key.replaceAll("_", " ")} (${m.parameter_id})`).join(", ")}</p>
            </Section>
          ) : null}
          <Section title="Source lines">
            <details className="text-sm">
              <summary className="cursor-pointer">Show the text with its line numbers</summary>
              <div className="mt-2 max-h-96 overflow-y-auto">
                {document.lines.map((line) => (
                  <p key={line.id}><span className="mr-2 text-muted-foreground">{line.id}</span>{line.text}</p>
                ))}
              </div>
            </details>
          </Section>
        </>
      ) : null}
    </div>
  );
}

function Rule({ rule, busy, onReview }: { rule: ExtractedRule; busy: boolean; onReview: (body: { action: string; value?: string; note?: string }) => void }) {
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [tone, words] = STATUS[rule.status];
  return (
    <div className="rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-navy">{rule.id}</span>
        <Pill tone={tone}>{words}</Pill>
        {rule.locked ? <Pill tone="bad">Mandatory: cannot be changed here</Pill> : null}
        {rule.flags.map((f) => <Pill key={f} tone="watch">{FLAG[f] ?? f}</Pill>)}
        {rule.current.state !== "to_review" ? <Pill tone={rule.current.state === "confirmed" ? "good" : "bad"}>{rule.current.state}</Pill> : null}
      </div>
      <p className="mt-1">“{rule.quote}” <span className="text-muted-foreground">({rule.lines.join(", ")})</span></p>
      <p className="text-muted-foreground">
        {rule.parameter_id ? `${rule.parameter_id}: document ${rule.value ?? "—"}, today ${rule.today ?? "—"}` : "No matching policy value"}
        {rule.current.value !== rule.value ? ` · corrected to ${rule.current.value}` : ""}
        {rule.condition ? ` · condition: ${rule.condition}` : ""}
        {rule.exception ? ` · exception: ${rule.exception}` : ""}
      </p>
      {rule.reviews.map((r, i) => (
        <p key={i} className="text-xs text-muted-foreground">{day(r.at)} · {r.by} · {r.action}{r.note ? ` — ${r.note}` : ""}</p>
      ))}
      <div className="mt-2 flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => onReview({ action: "confirm" })}>Confirm</Button>
        <input className={`${SELECT} w-28`} placeholder="New value" aria-label={`Corrected value for ${rule.id}`} value={value} onChange={(e) => setValue(e.target.value)} />
        <input className={SELECT} placeholder="Why" aria-label={`Reason for ${rule.id}`} value={note} onChange={(e) => setNote(e.target.value)} />
        <Button size="sm" variant="outline" disabled={busy || !value.trim() || !note.trim()} onClick={() => onReview({ action: "correct", value, note })}>Correct</Button>
        <Button size="sm" variant="ghost" disabled={busy || !note.trim()} onClick={() => onReview({ action: "reject", note })}>Reject</Button>
      </div>
    </div>
  );
}
