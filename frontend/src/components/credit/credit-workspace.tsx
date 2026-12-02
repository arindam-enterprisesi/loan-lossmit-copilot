"use client";

import { useCallback, useEffect, useState } from "react";
import { AssetFlags } from "@/components/assets/asset-flags";
import { JobProgress } from "@/components/documents/job-progress";
import { SELECT_CLASS } from "@/components/documents/select-class";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorNotice } from "@/components/shared/error-notice";
import { FlagChip } from "@/components/shared/flag-chip";
import { CardsSkeleton, TableSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api-error";
import { getLatestCreditAnalysis, runCreditAnalysis } from "@/lib/api";
import { accountTypeLabel, hasPastDue } from "@/lib/credit";
import type { CreditAnalysis } from "@/lib/credit-types";
import { formatDate, formatMoney } from "@/lib/format";
import type { Case } from "@/lib/types";
import { useJobPoll } from "@/lib/use-job";
import { CreditFigures } from "./credit-figures";
import { InquiriesTable } from "./inquiries-table";
import { LineLink } from "./line-link";
import { TradelinesTable } from "./tradelines-table";

interface CreditWorkspaceProps {
  cases: Case[];
  pillarSlug: string;
}

const messageOf = (e: unknown, fallback: string): string => (e instanceof Error ? e.message : fallback);

/**
 * Credit report analysis for one case: press Run, watch the job, then read the scores, the accounts, the
 * inquiries and the flags. Every figure is shown exactly as the backend returned it, with its working. The
 * report is a simulated sample and the screen says what it shows. It makes no credit decision.
 */
export function CreditWorkspace({ cases, pillarSlug }: CreditWorkspaceProps) {
  const [caseId, setCaseId] = useState<string | null>(cases[0]?.id ?? null);
  const [analysis, setAnalysis] = useState<CreditAnalysis | null>(null);
  const [loaded, setLoaded] = useState(false); // the check for an existing result has finished
  // What went wrong and which step "Try again" repeats.
  const [error, setError] = useState<{ message: string; retry: () => void } | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  // Loads the latest result. "Not run yet" (404) is a normal state, not an error.
  const load = useCallback(async () => {
    if (!caseId) return;
    try {
      setAnalysis(await getLatestCreditAnalysis(caseId));
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setAnalysis(null);
      else setError({ message: messageOf(e, "Could not load the credit analysis."), retry: () => void load() });
    } finally {
      setLoaded(true);
    }
  }, [caseId]);

  useEffect(() => {
    load();
  }, [load]);

  const { job } = useJobPoll(jobId, async (done) => {
    setRunning(false);
    if (done.status === "succeeded") await load();
    else
      setError({
        message: done.error ? `The analysis failed: ${done.error}` : "The analysis failed.",
        retry: () => void onRun(),
      });
  });

  const onRun = async () => {
    if (!caseId) return;
    setError(null);
    setRunning(true);
    try {
      setJobId((await runCreditAnalysis(caseId)).id);
    } catch (e) {
      setRunning(false);
      setError({ message: messageOf(e, "Could not start the analysis."), retry: () => void onRun() });
    }
  };

  const selectedCase = cases.find((c) => c.id === caseId);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-xs font-semibold text-muted-foreground">
          Case
          <select
            className={SELECT_CLASS}
            value={caseId ?? ""}
            onChange={(e) => {
              setAnalysis(null);
              setLoaded(false);
              setError(null);
              setJobId(null);
              setRunning(false);
              setCaseId(e.target.value);
            }}
          >
            {cases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
        <Button onClick={onRun} disabled={!caseId || running}>
          {analysis ? "Run again" : "Run analysis"}
        </Button>
      </div>

      {running && job ? <JobProgress job={job} subject="Credit report analysis" /> : null}
      {error ? <ErrorNotice message={error.message} onRetry={error.retry} /> : null}

      {!loaded ? (
        <div className="space-y-4">
          <CardsSkeleton count={2} label="Loading the credit analysis" />
          <TableSkeleton rows={4} columns={5} label="Loading the accounts" />
        </div>
      ) : !analysis ? (
        <EmptyState title={running ? "Calculating" : "Not run yet"}>
          {running
            ? "The result appears here when it is done."
            : `No credit analysis yet${selectedCase ? ` for ${selectedCase.title}` : ""}. Press Run analysis to read the scores, accounts and inquiries from the credit report.`}
        </EmptyState>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <FlagChip tone="info">{analysis.tag}</FlagChip>
            <FlagChip tone={analysis.settings_label === "illustrative" ? "warning" : "success"}>
              {analysis.settings_label === "illustrative" ? "Illustrative settings" : "Authoritative settings"}
            </FlagChip>
            <span>Run {formatDate(analysis.run_at)}</span>
          </div>

          {analysis.alerts.length > 0 ? (
            <section aria-labelledby="alerts-heading" className="space-y-3">
              <h2 id="alerts-heading" className="text-lg">
                Alerts on the report
              </h2>
              <AssetFlags flags={analysis.alerts} caseId={analysis.case_id} pillarSlug={pillarSlug} />
            </section>
          ) : null}

          <section aria-labelledby="summary-heading" className="space-y-3">
            <h2 id="summary-heading" className="text-lg">
              What the report shows
            </h2>
            <div className="rounded-xl border bg-card px-4 py-3">
              {analysis.summary.length === 0 ? (
                <p className="text-sm text-muted-foreground">Nothing to summarise.</p>
              ) : (
                <ul className="list-disc space-y-1 pl-5 text-sm text-navy">
                  {analysis.summary.map((s, i) => (
                    <li key={`${i}-${s}`}>{s}</li>
                  ))}
                </ul>
              )}
              <p className="mt-2 text-xs text-muted-foreground">{analysis.note}</p>
            </div>
          </section>

          <section aria-labelledby="figures-heading" className="space-y-3">
            <h2 id="figures-heading" className="text-lg">
              Scores and totals
            </h2>
            <CreditFigures analysis={analysis} pillarSlug={pillarSlug} />
          </section>

          <section aria-labelledby="tradelines-heading" className="space-y-3">
            <h2 id="tradelines-heading" className="text-lg">
              Accounts
            </h2>
            <TradelinesTable analysis={analysis} pillarSlug={pillarSlug} />
          </section>

          <section aria-labelledby="inquiries-heading" className="space-y-3">
            <h2 id="inquiries-heading" className="text-lg">
              Inquiries
            </h2>
            <InquiriesTable analysis={analysis} pillarSlug={pillarSlug} />
          </section>

          <section aria-labelledby="derogatory-heading" className="space-y-3">
            <h2 id="derogatory-heading" className="text-lg">
              Derogatory items
            </h2>
            {analysis.derogatory.length === 0 ? (
              <p className="rounded-xl border bg-card px-4 py-3 text-sm text-muted-foreground">None found on the report.</p>
            ) : (
              <ul className="divide-y rounded-xl border bg-card">
                {analysis.derogatory.map((t) => (
                  <li key={t.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm">
                    <span>
                      <span className="font-semibold text-navy">{t.creditor}</span>
                      <span className="text-muted-foreground">
                        {` · ${accountTypeLabel(t.account_type)}${t.status ? ` · ${t.status}` : ""}`}
                        {hasPastDue(t.past_due) ? ` · ${formatMoney(t.past_due)} past due` : ""}
                      </span>
                    </span>
                    <span className="text-xs text-muted-foreground">
                      <LineLink documentId={analysis.document_id} caseId={analysis.case_id} pillarSlug={pillarSlug} lineIds={t.line_ids} />
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="flags-heading" className="space-y-3">
            <h2 id="flags-heading" className="text-lg">
              Flags
            </h2>
            <AssetFlags flags={analysis.flags} caseId={analysis.case_id} pillarSlug={pillarSlug} />
          </section>
        </>
      )}
    </div>
  );
}
