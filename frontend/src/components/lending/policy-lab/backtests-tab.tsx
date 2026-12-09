"use client";

import { useCallback, useEffect, useState } from "react";
import { Pill, Section, day, useLoad } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { groupLabel, policyLab, type ApplicationDetail, type ApplicationRow, type Backtest, type Side } from "@/lib/policy-lab";
import { Grid, GuardGrid, PeriodGrid, SELECT, message, useAction } from "./shared";

const SHOW: [string, string][] = [
  ["changed", "All that changed"],
  ["newly_within", "Newly within limits"],
  ["no_longer_within", "No longer within limits"],
  ["all", "All applications"],
];

export function BacktestsTab({ backtestId, onSelect, onProposed }: {
  backtestId: string | null;
  onSelect: (id: string) => void;
  onProposed: (proposalId: string) => void;
}) {
  const list = useLoad(policyLab.backtests);
  const [run, setRun] = useState<Backtest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const action = useAction();

  useEffect(() => {
    setRun(null);
    setError(null);
    if (backtestId) policyLab.backtest(backtestId).then(setRun).catch((e) => setError(message(e)));
  }, [backtestId]);
  useEffect(() => {
    if (!backtestId && list.data?.items.length) onSelect(list.data.items[0].id);
  }, [backtestId, list.data, onSelect]);

  if (list.error) return <ErrorNotice message={list.error} onRetry={list.reload} />;
  if (list.data && !list.data.items.length && !backtestId) {
    return <p className="text-sm text-muted-foreground">No backtest yet. Build a challenger and run it.</p>;
  }
  return (
    <div className="space-y-4">
      <label className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-semibold">Backtest</span>
        <select className={SELECT} aria-label="Backtest" value={backtestId ?? ""} onChange={(e) => onSelect(e.target.value)}>
          {list.data?.items.map((b) => (
            <option key={b.id} value={b.id}>
              {day(b.at)} · {b.scenarios.join(", ")} · {b.dataset_name}
              {b.out_of_date ? " (out of date)" : ""}
            </option>
          ))}
        </select>
      </label>
      {error ? <ErrorNotice message={error} /> : null}
      {action.error ? <ErrorNotice message={action.error} /> : null}
      {!run ? <p className="text-sm text-muted-foreground">Loading…</p> : (
        <>
          {run.dataset.note ? <p className="text-sm"><Pill tone="watch">Synthetic data</Pill> {run.dataset.note}</p> : null}
          <p className="text-sm text-muted-foreground">{run.note}</p>
          {run.out_of_date ? <Pill tone="bad">Out of date: the policy changed after this run</Pill> : null}
          <Section title="Today against the challengers">
            <Grid
              label="Figures"
              head={["Measure", "Today", ...run.scenarios.map((s) => s.name)]}
              rows={run.scenarios[0].metrics.map((m, i) => [m.label, m.today, ...run.scenarios.map((s) => <strong key={s.name}>{s.metrics[i].proposed}</strong>)])}
            />
          </Section>
          {run.scenarios.map((scenario, index) => (
            <Section key={index} title={scenario.name}>
              <ul className="text-sm">
                {scenario.changes.map((c) => (
                  <li key={c.parameter_id}>
                    {c.name} ({c.parameter_id}): {c.from_shown} → <strong>{c.to_shown}</strong>
                    {c.regional ? " · needs a regional policy change" : ""}
                  </li>
                ))}
              </ul>
              <GuardGrid label={`Guards for ${scenario.name}`} guards={scenario.result.guards} />
              <PeriodGrid label={`Periods for ${scenario.name}`} periods={scenario.result.periods} />
              <Grid
                label={`Rules for ${scenario.name}`}
                head={["Rule that keeps files out of limits", "Today", "Challenger"]}
                rows={scenario.rules.map((r) => [`${r.title} (${r.rule_id})`, r.today, r.proposed])}
              />
              <Grid
                label={`Movement for ${scenario.name}`}
                head={["Today", "Challenger", "Applications"]}
                rows={scenario.result.movement.table.filter((m) => m.from !== m.to).map((m) => [groupLabel(m.from), groupLabel(m.to), m.count])}
              />
              <details className="text-sm">
                <summary className="cursor-pointer font-semibold text-navy">Within limits by segment</summary>
                {Object.entries(scenario.result.segments).map(([name, cells]) => (
                  <Grid
                    key={name}
                    label={name}
                    head={[name, "Today", "Challenger"]}
                    rows={cells.map((cell) => [cell.label, run.champion.segments[name]?.find((c) => c.label === cell.label)?.within_rate.shown ?? "—", cell.within_rate.shown])}
                  />
                ))}
              </details>
              <Button
                size="sm"
                variant="outline"
                disabled={action.busy || run.out_of_date}
                onClick={() =>
                  action.run(async () => {
                    const changes = scenario.changes.map((c) => ({ parameter_id: c.parameter_id, value: c.to }));
                    const created = await policyLab.createProposal({ title: scenario.name, changes });
                    await policyLab.report(created.id, run.id);
                    onProposed(created.id);
                  })
                }
              >
                Make a proposed change with its report
              </Button>
            </Section>
          ))}
          <Applications run={run} />
        </>
      )}
    </div>
  );
}

function Applications({ run }: { run: Backtest }) {
  const [scenario, setScenario] = useState(0);
  const [show, setShow] = useState("changed");
  const [found, setFound] = useState<{ total: number; items: ApplicationRow[] } | null>(null);
  const [open, setOpen] = useState<ApplicationDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setFound(null);
    policyLab.applications(run.id, scenario, show).then(setFound).catch((e) => setError(message(e)));
  }, [run.id, scenario, show]);
  useEffect(load, [load]);

  return (
    <Section title="Applications behind the figures">
      <div className="flex flex-wrap gap-2">
        <select className={SELECT} aria-label="Challenger" value={scenario} onChange={(e) => setScenario(Number(e.target.value))}>
          {run.scenarios.map((s, i) => (
            <option key={i} value={i}>{s.name}</option>
          ))}
        </select>
        <select className={SELECT} aria-label="Which applications" value={show} onChange={(e) => setShow(e.target.value)}>
          {SHOW.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </div>
      {error ? <ErrorNotice message={error} /> : null}
      {found ? (
        <>
          <p className="text-sm text-muted-foreground">
            {found.total} applications{found.total > found.items.length ? `, first ${found.items.length} shown` : ""}.
          </p>
          <Grid
            label="Applications"
            head={["Reference", "Date", "Amount (BBD)", "Months", "Today", "Challenger"]}
            rows={found.items.map((a) => [
              <button
                key="r"
                type="button"
                className="text-teal underline"
                onClick={() => policyLab.application(run.id, a.row_id, scenario).then(setOpen).catch((e) => setError(message(e)))}
              >
                {a.reference}
              </button>,
              a.application_date,
              a.amount,
              a.term_months,
              groupLabel(a.today),
              groupLabel(a.proposed),
            ])}
          />
        </>
      ) : null}
      <Sheet open={open !== null} onOpenChange={(next) => (next ? null : setOpen(null))}>
        <SheetContent className="overflow-y-auto data-[side=right]:sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>{open?.reference}</SheetTitle>
          </SheetHeader>
          {open ? (
            <div className="space-y-4 px-4 pb-6 text-sm">
              {open.gates.map((g) => (
                <Pill key={g.id} tone="bad">{g.title}</Pill>
              ))}
              <p>
                Recorded by a person: {open.recorded_outcome?.replaceAll("_", " ") ?? "nothing"}.{" "}
                {open.repayment.booked
                  ? `A loan was made: ${open.repayment.months_on_book} months on book, worst ${open.repayment.worst_days_past_due_12m} days past due in 12 months.`
                  : "No loan was made, so there is no repayment history."}
              </p>
              {open.booked_terms?.differs ? (
                <p>
                  <Pill tone="watch">Booked on other terms</Pill> Asked for BBD {open.application?.amount} over {open.application?.term_months} months;
                  lent BBD {open.booked_terms.amount} over {open.booked_terms.term_months} months. The repayment history is about the loan that was made.
                </p>
              ) : null}
              <div className="grid gap-4 sm:grid-cols-2">
                <OneSide title="Today" side={open.today} />
                <OneSide title="Challenger" side={open.proposed} />
              </div>
            </div>
          ) : null}
        </SheetContent>
      </Sheet>
    </Section>
  );
}

function OneSide({ title, side }: { title: string; side: Side }) {
  return (
    <div className="space-y-2">
      <p className="font-semibold text-navy">{title}: {groupLabel(side.group)}</p>
      {side.results.filter((r) => r.status !== "within").map((r) => (
        <p key={`${r.rule_id}-${r.detail}`}>
          <span className="font-semibold">{r.rule_id}</span> {r.title}: {r.detail} <span className="text-muted-foreground">({r.status.replaceAll("_", " ")}, {r.clause})</span>
        </p>
      ))}
      <details>
        <summary className="cursor-pointer">Figures and working</summary>
        {side.figures.map((f) => (
          <p key={f.name}>
            {f.name.replaceAll("_", " ")}: <strong>{f.shown}</strong>
            <span className="block text-muted-foreground">{f.working}</span>
          </p>
        ))}
      </details>
    </div>
  );
}
