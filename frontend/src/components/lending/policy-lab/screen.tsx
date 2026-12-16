"use client";

import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Pill } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { policyLab, type Dataset } from "@/lib/policy-lab";
import { AnalysisTab } from "./analysis-tab";
import { BacktestsTab } from "./backtests-tab";
import { ChallengersTab } from "./challengers-tab";
import { CopilotPanel } from "./copilot-panel";
import { DataTab } from "./data-tab";
import { DocumentsTab } from "./documents-tab";
import { PolicyTab } from "./policy-tab";
import { ReviewsTab } from "./reviews-tab";
import { SELECT, message, type Draft } from "./shared";

const TABS = ["Policy", "Documents", "Data", "Analysis", "Challengers", "Backtests", "Reviews"];

export function PolicyLabScreen() {
  const [tab, setTab] = useState("Policy");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [backtestId, setBacktestId] = useState<string | null>(null);
  const [proposalId, setProposalId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [error, setError] = useState<string | null>(null);

  const loadDatasets = useCallback(async () => {
    try {
      const { items } = await policyLab.datasets();
      setDatasets(items);
      setDatasetId((current) => current ?? items.find((d) => d.status === "ready")?.id ?? null);
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, []);
  useEffect(() => {
    loadDatasets();
  }, [loadDatasets]);

  const use = (draft: Draft) => {
    setDrafts((before) => [...before.slice(-4), draft]);
    setTab("Challengers");
  };
  const toProposal = (id: string) => {
    setProposalId(id);
    setTab("Reviews");
  };
  const selected = datasets.find((d) => d.id === datasetId);
  const usable = selected?.status === "ready" ? selected.id : null;
  const needsData = <p className="text-sm text-muted-foreground">Choose or create data on the Data tab first.</p>;

  return (
    <div className="space-y-4">
      <PageHeader title="Policy lab" description="Test changes to the personal loan policy on past applications. The policy in force is never changed here." />
      <div className="flex flex-wrap items-center gap-3 print:hidden">
        <label className="flex items-center gap-2 text-sm">
          <span className="font-semibold">Data</span>
          <select className={SELECT} aria-label="Data" value={datasetId ?? ""} onChange={(e) => setDatasetId(e.target.value || null)}>
            {!datasets.length ? <option value="">No data yet</option> : null}
            {datasets.map((d) => (
              <option key={d.id} value={d.id}>{d.name}</option>
            ))}
          </select>
        </label>
        {selected?.source === "synthetic" ? <Pill tone="watch">Synthetic data</Pill> : null}
        <CopilotPanel datasetId={usable} backtestId={backtestId} onUse={use} />
      </div>
      {error ? <ErrorNotice message={error} onRetry={loadDatasets} /> : null}
      <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
        <TabsList className="flex-wrap print:hidden">
          {TABS.map((name) => (
            <TabsTrigger key={name} value={name}>{name}</TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="Policy"><PolicyTab /></TabsContent>
        <TabsContent value="Documents"><DocumentsTab onProposed={toProposal} /></TabsContent>
        <TabsContent value="Data">
          <DataTab datasets={datasets} selected={datasetId} onSelect={setDatasetId} onChanged={loadDatasets} />
        </TabsContent>
        {/* Kept mounted so coming back to the tab shows the result at once instead of testing the policy again. */}
        <TabsContent value="Analysis" keepMounted>{usable ? <AnalysisTab datasetId={usable} onUse={use} /> : needsData}</TabsContent>
        <TabsContent value="Challengers">
          <ChallengersTab
            drafts={drafts}
            setDrafts={setDrafts}
            datasetId={usable}
            onRun={(id) => {
              setBacktestId(id);
              setTab("Backtests");
            }}
            onSaved={toProposal}
          />
        </TabsContent>
        <TabsContent value="Backtests"><BacktestsTab backtestId={backtestId} onSelect={setBacktestId} onProposed={toProposal} /></TabsContent>
        <TabsContent value="Reviews"><ReviewsTab proposalId={proposalId} onSelect={setProposalId} datasetId={usable} /></TabsContent>
      </Tabs>
    </div>
  );
}
