"use client";

import { useEffect, useState } from "react";
import { Pill, Section, day } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { policyLab, type Dataset } from "@/lib/policy-lab";
import { Grid, download, useAction } from "./shared";

export function DataTab({ datasets, selected, onSelect, onChanged }: {
  datasets: Dataset[];
  selected: string | null;
  onSelect: (id: string) => void;
  onChanged: () => Promise<void>;
}) {
  const { busy, error, run } = useAction();
  const [detail, setDetail] = useState<Dataset | null>(null);

  useEffect(() => {
    setDetail(null);
    if (selected) policyLab.dataset(selected).then(setDetail).catch(() => setDetail(null));
  }, [selected]);

  const added = async (dataset: Dataset) => {
    await onChanged();
    onSelect(dataset.id);
  };

  return (
    <div className="space-y-4">
      {error ? <ErrorNotice message={error} /> : null}
      <Section title="Past applications" note="Synthetic data to try the lab, or a CSV of anonymised applications in the same shape.">
        <div className="flex flex-wrap items-center gap-2">
          <Button disabled={busy} onClick={() => run(async () => added(await policyLab.createSynthetic()))}>
            {busy ? "Working…" : "Create synthetic data"}
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => run(async () => download("applications-template.csv", await policyLab.template(), "text/csv"))}>
            Download CSV template
          </Button>
          <label className="text-sm">
            <span className="mr-2 font-semibold">Import a CSV</span>
            <input
              type="file"
              accept=".csv,text/csv"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) run(async () => added(await policyLab.importDataset(file)));
              }}
            />
          </label>
        </div>
        {datasets.length ? (
          <Grid
            label="Datasets"
            head={["Name", "Source", "Applications", "Left out", "State", ""]}
            rows={datasets.map((d) => [
              d.name,
              <Pill key="s" tone={d.source === "synthetic" ? "watch" : "plain"}>{d.source === "synthetic" ? "Synthetic data" : "Imported"}</Pill>,
              d.row_count.toLocaleString("en-US"),
              d.excluded_count,
              d.status === "ready" ? "Ready" : "Too many rows left out",
              d.id === selected ? <span key="x" className="font-semibold">Selected</span> : (
                <Button key="x" size="sm" variant="outline" onClick={() => onSelect(d.id)}>Use</Button>
              ),
            ])}
          />
        ) : (
          <p className="text-sm text-muted-foreground">No data yet.</p>
        )}
      </Section>
      {detail?.quality ? (
        <Section title="Data quality" note={detail.note ?? undefined}>
          <p className="text-sm">
            Applications from {detail.quality.from ? day(detail.quality.from) : "—"} to {detail.quality.to ? day(detail.quality.to) : "—"}.{" "}
            {detail.quality.loans} loans, {detail.quality.loans_with_history} with 12 months of history, {detail.quality.bad_loans} that went 90 or more days past due.
          </p>
          <p className="text-sm">
            Recorded by a person:{" "}
            {Object.entries(detail.quality.outcomes).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", ")}.
          </p>
          {detail.quality.issue_count ? (
            <Grid
              label="Rows with problems"
              head={["Line", "Reference", "Level", "Problem"]}
              rows={detail.quality.issues.slice(0, 30).map((i) => [i.line, i.reference, i.level === "error" ? "Left out" : "Warning", i.message])}
            />
          ) : null}
        </Section>
      ) : null}
    </div>
  );
}
