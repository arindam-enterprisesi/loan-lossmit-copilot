"use client";

import { useState } from "react";
import { Pill, Section, day, useLoad } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { policyLab } from "@/lib/policy-lab";
import { Grid } from "./shared";

const CLASS: Record<string, string> = {
  mandatory: "Mandatory",
  exception_based: "Exception-based",
  configurable: "Configurable",
  manual_only: "Configurable, by a person only",
  conditional: "Conditional",
  not_in_lab: "Not changed here",
};

export function PolicyTab() {
  const { data, error, reload } = useLoad(policyLab.policy);
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <ErrorNotice message={error} onRetry={reload} />;
  if (!data) return <p className="text-sm text-muted-foreground">Loading the policy…</p>;
  const clause = data.rules.find((r) => r.rule_id === open);
  return (
    <div className="space-y-4">
      <Section title="Rules in force" note={`Version ${data.version}. Illustrative demo values, not official policy.`}>
        <Grid
          label="Rules in force"
          head={["ID", "Value", "What it means", "Class", "Rule"]}
          rows={data.parameters.map((p) => [
            <span key="id" className="font-semibold text-navy">{p.id}</span>,
            p.shown,
            <span key="m">
              {p.meaning}
              <span className="block text-xs text-muted-foreground">
                Source: {p.source}
                {p.regional ? " · regional policy" : ""}
                {p.used ? "" : " · no check reads it"}
              </span>
            </span>,
            <Pill key="c" tone={p.class === "mandatory" ? "bad" : "plain"}>{CLASS[p.class] ?? p.class}</Pill>,
            p.rule_id ? (
              <button key="r" type="button" className="text-teal underline" onClick={() => setOpen(p.rule_id)}>
                {p.rule_id}
              </button>
            ) : null,
          ])}
        />
        {clause ? (
          <div className="rounded-lg border bg-accent p-3 text-sm">
            <p className="font-semibold text-navy">{clause.rule_id}: {clause.title}</p>
            {clause.passages.map((passage) => (
              <div key={passage.ref} className="mt-2">
                <p className="text-xs text-muted-foreground">{passage.source} · {passage.heading}</p>
                {passage.lines.map((line) => (
                  <p key={line}>{line}</p>
                ))}
              </div>
            ))}
          </div>
        ) : null}
      </Section>
      <Section title="Controls a change can never switch off">
        <ul className="list-disc pl-5 text-sm">
          {data.fixed_controls.map((c) => (
            <li key={c.id}>{c.title} <span className="text-muted-foreground">({c.id})</span></li>
          ))}
        </ul>
      </Section>
      <Section title="Consistency notes">
        <ul className="list-disc pl-5 text-sm">
          {data.consistency.map((note) => (
            <li key={note.text}>{note.text}</li>
          ))}
        </ul>
      </Section>
      <Section title="Version history" note="Every policy version the lab has seen.">
        <ul className="space-y-2 text-sm">
          {data.history.map((v) => (
            <li key={v.version}>
              <span className="font-semibold">{v.version}</span> · first seen {day(v.first_seen)} {v.current ? <Pill tone="good">In force</Pill> : null}
              {v.changes.map((c) => (
                <span key={c.parameter_id} className="block text-muted-foreground">
                  {c.parameter_id}: {c.from ?? "—"} → {c.to ?? "—"}
                </span>
              ))}
            </li>
          ))}
        </ul>
      </Section>
    </div>
  );
}
