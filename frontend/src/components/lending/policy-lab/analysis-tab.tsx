"use client";

import { useCallback, useEffect, useState } from "react";
import { Pill, Section } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { StatCard } from "@/components/shared/stat-card";
import { Button } from "@/components/ui/button";
import { GROUPS, passes, policyLab, type Analysis, type Candidate, type SuggestionRun } from "@/lib/policy-lab";
import { Bar, GuardGrid, message, useAction, usePoll, type Draft } from "./shared";

const waiting = (run: SuggestionRun | null) => run?.status === "queued" || run?.status === "running";

export function AnalysisTab({ datasetId, onUse }: { datasetId: string; onUse: (draft: Draft) => void }) {
  const [data, setData] = useState<Analysis | null>(null);
  const [run, setRun] = useState<SuggestionRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const action = useAction();

  const load = useCallback(() => {
    setError(null);
    policyLab
      .analysis(datasetId)
      .then((found) => {
        setData(found);
        setRun(found.latest_suggestions);
      })
      .catch((e) => setError(message(e)));
  }, [datasetId]);
  useEffect(() => {
    setData(null);
    load();
  }, [load]);
  usePoll(waiting(run), () => {
    if (run) policyLab.suggestions(run.id).then(setRun).catch((e) => setError(message(e)));
  });

  if (error) return <ErrorNotice message={error} onRetry={load} />;
  if (!data) return <p className="text-sm text-muted-foreground">Testing today&apos;s policy on the applications…</p>;
  const summary = data.champion;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard value={summary.within_rate.shown} label="Within limits today" hint={summary.within_rate.working} />
        <StatCard value={summary.risk.observed_bad_rate.shown} label="Observed bad rate" hint={summary.risk.observed_bad_rate.working} />
        <StatCard value={summary.lending_volume.shown} label="Requested within limits" hint="Not a forecast of bookings" />
      </div>
      <Section title="Results under today's policy">
        {GROUPS.map(([code, label]) => (
          <Bar key={code} label={label} count={summary.groups[code] ?? 0} total={summary.applications} />
        ))}
      </Section>
      <Section title="Where applications stop" note="Counted by code. The numbers in front are cited by suggestions and the copilot.">
        <ul className="space-y-1 text-sm">
          {data.findings.map((f) => (
            <li key={f.id}>
              <span className="mr-2 font-semibold text-navy">{f.id}</span>
              {f.text}
            </li>
          ))}
        </ul>
      </Section>
      <Section title="Portfolio guards today">
        <GuardGrid label="Guards today" guards={summary.guards} />
        {summary.different_terms_count && summary.different_terms_count.value !== "0" ? (
          <p className="text-sm text-muted-foreground">
            {summary.different_terms_count.shown} past loans were booked on another amount or term than asked. Each is judged on the terms it was booked on.
          </p>
        ) : null}
      </Section>
      <Section title="Suggested changes" note="Code makes and tests each candidate. The AI only picks among those that pass every guard and says why.">
        <Button
          disabled={action.busy || waiting(run)}
          onClick={() => action.run(async () => setRun(await policyLab.suggest(datasetId)))}
        >
          {waiting(run) ? "Searching… this can take a few minutes" : "Ask for suggestions"}
        </Button>
        {action.error ? <ErrorNotice message={action.error} /> : null}
        {run?.status === "failed" ? <ErrorNotice message={run.error ?? "The search failed."} /> : null}
        {run?.output ? <Suggestions output={run.output} onUse={onUse} /> : null}
      </Section>
    </div>
  );
}

function Suggestions({ output, onUse }: { output: NonNullable<SuggestionRun["output"]>; onUse: (draft: Draft) => void }) {
  const { search, advice, advice_unavailable: unavailable } = output;
  const why = (c: Candidate) => advice?.suggestions.find((s) => s.candidate_id === c.id);
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {search.tried} combinations tested. Today: {search.today.within_rate_shown} within limits, estimated bad rate {search.today.estimated_bad_rate_shown}.
      </p>
      {search.periods ? (
        <p className="text-sm text-muted-foreground">
          Searched on {search.periods.searched.toLocaleString("en-US")} applications up to {search.periods.cut}, then checked on the{" "}
          {search.periods.checked.toLocaleString("en-US")} after it.
        </p>
      ) : null}
      {advice?.note ? <p className="text-sm">{advice.note}</p> : null}
      {unavailable ? <p className="text-sm text-muted-foreground">AI explanation not available: {unavailable}</p> : null}
      {search.candidates.length === 0 ? <p className="text-sm">No change adds applications within limits.</p> : null}
      {search.candidates.map((c) => (
        <div key={c.id} className="rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-navy">{c.id}</span>
            <Pill tone={c.passes ? "good" : "bad"}>{c.passes ? "Passes every guard" : "Does not pass the guards"}</Pill>
            {why(c) ? <Pill tone="watch">Picked by the AI</Pill> : null}
            {c.regional ? <Pill>Needs a regional policy change</Pill> : null}
            {c.not_accepted_before ? <Pill tone="bad">Not accepted before</Pill> : null}
          </div>
          <ul className="mt-1">
            {c.changes.map((x) => (
              <li key={x.parameter_id}>
                {x.name} ({x.parameter_id}): {x.from_shown} → <strong>{x.to_shown}</strong> {x.direction ? <span className="text-muted-foreground">({x.direction})</span> : null}
              </li>
            ))}
          </ul>
          <p className="mt-1">
            {c.newly_within} newly within limits, {c.no_longer_within} no longer within. Within limits {c.within_rate_shown}; estimated bad rate {c.estimated_bad_rate_shown}.
          </p>
          {c.guards.filter((g) => !passes(g.state)).map((g) => (
            <p key={g.id} className="text-muted-foreground">Not passed: {g.title}</p>
          ))}
          {c.later ? (
            <div className="mt-1">
              <Pill tone={c.later.passes ? "good" : "watch"}>{c.later.passes ? "Holds on the later period" : "Does not hold on the later period"}</Pill>{" "}
              {c.later.newly_within} newly within limits, estimated bad rate {c.later.estimated_bad_rate}.
              {c.later.guards_not_passed.length ? <span className="block text-muted-foreground">Not passed later: {c.later.guards_not_passed.join(", ")}</span> : null}
            </div>
          ) : null}
          {why(c) ? (
            <div className="mt-2 rounded bg-accent p-2">
              <p>{why(c)?.why} <span className="text-muted-foreground">{why(c)?.finding_ids.join(", ")}</span></p>
              {why(c)?.check_first.map((line) => <p key={line}>Check: {line}</p>)}
            </div>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            className="mt-2"
            onClick={() => onUse({ name: `Suggestion ${c.id}`, origin: "advisor", changes: c.changes.map((x) => ({ parameter_id: x.parameter_id, value: x.to })) })}
          >
            Use as challenger
          </Button>
        </div>
      ))}
    </div>
  );
}
