"use client";

import { Labelled, Section, FIELD, useLoad } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { policyLab, type Parameter } from "@/lib/policy-lab";
import { SELECT, useAction, type Draft } from "./shared";

const MAX = 5;

export function ChallengersTab({ drafts, setDrafts, datasetId, onRun, onSaved }: {
  drafts: Draft[];
  setDrafts: (drafts: Draft[]) => void;
  datasetId: string | null;
  onRun: (backtestId: string) => void;
  onSaved: (proposalId: string) => void;
}) {
  const policy = useLoad(policyLab.policy);
  const { busy, error, run } = useAction();
  if (policy.error) return <ErrorNotice message={policy.error} onRetry={policy.reload} />;
  if (!policy.data) return <p className="text-sm text-muted-foreground">Loading the policy…</p>;
  const changeable = policy.data.parameters.filter((p) => p.changeable);
  const byId = new Map(changeable.map((p) => [p.id, p]));
  const put = (index: number, draft: Draft) => setDrafts(drafts.map((d, i) => (i === index ? draft : d)));
  const ready = drafts.length > 0 && drafts.every((d) => d.changes.length > 0 && d.changes.every((c) => c.value.trim() !== ""));

  return (
    <div className="space-y-4">
      {error ? <ErrorNotice message={error} /> : null}
      <p className="text-sm text-muted-foreground">
        A challenger is a copy of today&apos;s policy with some values changed. Nothing here changes the policy in force.
      </p>
      {drafts.map((draft, index) => (
        <Section key={index} title={`Challenger ${index + 1}`}>
          <Labelled label="Name">
            <input className={FIELD} value={draft.name} aria-label={`Name of challenger ${index + 1}`} onChange={(e) => put(index, { ...draft, name: e.target.value })} />
          </Labelled>
          {draft.changes.map((change, row) => {
            const parameter = byId.get(change.parameter_id);
            return (
              <div key={row} className="flex flex-wrap items-center gap-2 text-sm">
                <select
                  className={SELECT}
                  aria-label="Policy value"
                  value={change.parameter_id}
                  onChange={(e) => {
                    const next = byId.get(e.target.value);
                    put(index, { ...draft, changes: draft.changes.map((c, i) => (i === row ? { parameter_id: e.target.value, value: next?.value ?? "" } : c)) });
                  }}
                >
                  {changeable.map((p) => (
                    <option key={p.id} value={p.id}>{p.id} — {p.key.replaceAll("_", " ")}</option>
                  ))}
                </select>
                <span className="text-muted-foreground">today {parameter?.shown ?? "—"} →</span>
                <input
                  className={`${SELECT} w-28`}
                  aria-label={`New value for ${change.parameter_id}`}
                  value={change.value}
                  onChange={(e) => put(index, { ...draft, changes: draft.changes.map((c, i) => (i === row ? { ...c, value: e.target.value } : c)) })}
                />
                <Hint parameter={parameter} />
                <Button size="sm" variant="ghost" onClick={() => put(index, { ...draft, changes: draft.changes.filter((_, i) => i !== row) })}>
                  Remove
                </Button>
              </div>
            );
          })}
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={draft.changes.length >= changeable.length}
              onClick={() => {
                const next = changeable.find((p) => !draft.changes.some((c) => c.parameter_id === p.id));
                if (next) put(index, { ...draft, changes: [...draft.changes, { parameter_id: next.id, value: next.value ?? "" }] });
              }}
            >
              Add a value
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy || draft.changes.length === 0}
              onClick={() => run(async () => onSaved((await policyLab.createProposal({ title: draft.name, changes: draft.changes, origin: draft.origin ?? "manual" })).id))}
            >
              Save as proposed change
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setDrafts(drafts.filter((_, i) => i !== index))}>
              Delete challenger
            </Button>
          </div>
        </Section>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" disabled={drafts.length >= MAX} onClick={() => setDrafts([...drafts, { name: `Challenger ${drafts.length + 1}`, changes: [] }])}>
          New challenger
        </Button>
        <Button
          disabled={busy || !ready || !datasetId}
          onClick={() => run(async () => onRun((await policyLab.runBacktest(datasetId as string, drafts.map(({ name, changes }) => ({ name, changes })))).id))}
        >
          {busy ? "Running…" : "Run backtest"}
        </Button>
        {!datasetId ? <span className="text-sm text-muted-foreground">Choose data on the Data tab first.</span> : null}
      </div>
    </div>
  );
}

function Hint({ parameter }: { parameter?: Parameter }) {
  if (!parameter) return null;
  const notes = [
    parameter.unit === "ratio" ? "write 42% as 0.42" : parameter.unit,
    parameter.regional ? "regional policy" : null,
    parameter.reprices ? "also changes some interest rates" : null,
    parameter.class === "conditional" ? "applies only to variable rates" : null,
    parameter.lab_limits ? `lab limits ${parameter.lab_limits.min} to ${parameter.lab_limits.max}` : null,
  ].filter(Boolean);
  return <span className="text-xs text-muted-foreground">{notes.join(" · ")}</span>;
}
