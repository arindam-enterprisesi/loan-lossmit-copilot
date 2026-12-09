"use client";

import { useState, type ReactNode } from "react";
import { SELECT_CLASS } from "@/components/documents/select-class";
import { AgentSteps, RunLog } from "@/components/copilot/agent-steps";
import { ReportNotices } from "@/components/copilot/report-notices";
import { SignOffBar } from "@/components/copilot/sign-off-bar";
import { PassagePanel } from "@/components/guidelines/passage-panel";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorNotice } from "@/components/shared/error-notice";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { addLmAnnotation, getLatestLmRecommendation, overrideLmCondition, rerunLmAgent, returnLmReview, runLmRecommendation, signOffLm, startPipeline } from "@/lib/api";
import type { AnnotationSection, OverrideRequest, SignOffResult } from "@/lib/copilot-types";
import { notesFor } from "@/lib/copilot";
import { formatDate } from "@/lib/format";
import type { Case } from "@/lib/types";
import { useAgentRun } from "@/lib/use-agent-run";
import { useJobPoll } from "@/lib/use-job";
import { RunProgress } from "@/components/copilot/run-progress";
import { ReviewPanel } from "@/components/review/review-panel";
import { LenderView } from "./lender-view";
import { OutOfDateNotice } from "./out-of-date-notice";
import { GuidelineReferences, Removals, ReportOptions, Scenarios } from "./report-parts";
import { RuleSetBanner } from "./rule-set-banner";
import { SectionNotes } from "./section-notes";
import { Waterfall } from "./waterfall";

interface RecommendationWorkspaceProps {
  cases: Case[];
}

function BulletSection({ id, title, items, notes }: { id: string; title: string; items: string[]; notes?: ReactNode }) {
  if (items.length === 0) return null;
  return (
    <section aria-labelledby={id} className="space-y-2">
      <h3 id={id} className="text-base text-navy">
        {title}
      </h3>
      <ul className="list-disc space-y-1 pl-5 text-sm text-navy">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
      {notes}
    </section>
  );
}

/**
 * The Loss Mitigation recommendation for one case. The rules decide every condition and work out the lender view in
 * code, so the lender view and the waterfall are there as soon as it runs; then three agents research, write and
 * check the report. It is a draft for the specialist and an authorized decision-maker. It decides nothing, and
 * "Met" says only that an option's conditions are met.
 */
export function RecommendationWorkspace({ cases }: RecommendationWorkspaceProps) {
  const [caseId, setCaseId] = useState<string | null>(cases[0]?.id ?? null);
  const [passageId, setPassageId] = useState<string | null>(null);
  const run = useAgentRun({
    caseId,
    fetchLatest: getLatestLmRecommendation,
    start: runLmRecommendation,
    rerun: rerunLmAgent,
  });
  const { data, setData } = run;
  const selectedCase = cases.find((c) => c.id === caseId);
  const report = data?.report ?? null;
  const anyOverride = data?.waterfall.some((o) => o.overridden) ?? false;
  const outOfDate = Boolean(report && data?.report_out_of_date);

  // "Run research and report again" is a pipeline run: it is followed here, then the result is loaded again.
  const [again, setAgain] = useState<{ caseId: string; jobId: string | null } | null>(null);
  const running = again !== null && again.caseId === caseId;
  useJobPoll(running ? again.jobId : null, (ended) => {
    setAgain(null);
    void run.reload().then(() => {
      if (ended.status === "failed") run.setError({ message: ended.error ?? "The pipeline did not finish.", retry: () => void onRunAgain() });
    });
  });
  const onRunAgain = async () => {
    if (!caseId) return;
    setAgain({ caseId, jobId: null });
    run.setError(null);
    try {
      const job = await startPipeline(caseId);
      setAgain({ caseId, jobId: job.id });
    } catch (e) {
      setAgain(null);
      run.setError({ message: e instanceof Error ? e.message : "Could not start the pipeline.", retry: () => void onRunAgain() });
    }
  };

  // The backend recomputes every option's status and answers with the recommendation as it now stands.
  const onOverride = async (conditionId: string, req: OverrideRequest) => {
    if (!caseId) return;
    setData(await overrideLmCondition(caseId, conditionId, req));
  };
  const onAnnotate = async (section: AnnotationSection, text: string) => {
    if (!caseId) return;
    setData(await addLmAnnotation(caseId, { section, text }));
  };
  const onReturn = async (reason: string) => {
    if (!caseId) return;
    setData(await returnLmReview(caseId, reason));
  };
  const reviewWaiting = data?.review.state === "awaiting_second" || data?.review.state === "returned";
  const notes = (section: AnnotationSection) => (
    <SectionNotes section={section} notes={notesFor(data?.annotations ?? [], section)} onAdd={onAnnotate} canAdd={report !== null} />
  );
  const onSignOff = async (note: string): Promise<SignOffResult> => {
    if (!caseId) throw new Error("No case is selected.");
    const result = await signOffLm(caseId, note);
    await run.reload();
    return result;
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-xs font-semibold text-muted-foreground">
          Case
          <select className={SELECT_CLASS} value={caseId ?? ""} onChange={(e) => setCaseId(e.target.value)}>
            {cases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
        <Button onClick={run.start} disabled={!caseId || run.working}>
          {run.working ? "Running…" : data ? "Run again" : "Run recommendation"}
        </Button>
        {report ? <span className="pb-2 text-xs text-muted-foreground">Report version {report.version} · {formatDate(report.created_at)}</span> : null}
      </div>

      {run.working ? <RunProgress job={run.job} hasPreviousReport={Boolean(data?.report)} askFailed={Boolean(run.jobError)} /> : null}

      {run.error ? <ErrorNotice message={run.error.message} onRetry={run.error.retry} /> : null}

      {!run.loaded ? (
        <CardsSkeleton count={3} label="Loading the recommendation" />
      ) : !data && !run.working ? (
        <EmptyState title="Not run yet">
          {`No recommendation yet${selectedCase ? ` for ${selectedCase.title}` : ""}. Press Run recommendation: the rules are applied to the case at once, then three agents write and check the report.`}
        </EmptyState>
      ) : (
        <>
          {data?.rule_set ? <RuleSetBanner ruleSet={data.rule_set} /> : null}

          {data?.lender_view ? <LenderView view={data.lender_view} /> : null}

          {data && data.waterfall.length > 0 ? (
            <>
              <Waterfall options={data.waterfall} onOverride={onOverride} onOpenPassage={setPassageId} />
              {notes("waterfall")}
            </>
          ) : null}

          <section aria-labelledby="agents-heading" className="space-y-3">
            <h2 id="agents-heading" className="text-lg">
              Agents
            </h2>
            <AgentSteps runs={data?.agent_runs ?? []} onRerun={run.rerun} />
            <RunLog entries={data?.run_log ?? []} onRerun={run.rerun} />
          </section>

          {!report || !data ? (
            <EmptyState title="Writing the report">The report appears here when the agents are done.</EmptyState>
          ) : (
            <>
              {outOfDate ? <OutOfDateNotice running={running} onRunAgain={() => void onRunAgain()} /> : null}

              <section aria-labelledby="report-heading" className="space-y-4">
                <h2 id="report-heading" className="text-lg">
                  Report
                </h2>
                <ReportNotices
                  notice={report.notice ?? data.notice}
                  criticMissing={report.critic_missing}
                  extra={anyOverride ? ["Overrides are shown on the cards above. The report text below was written before them."] : []}
                />
                <section aria-labelledby="lender-text-heading" className="space-y-1">
                  <h3 id="lender-text-heading" className="text-base text-navy">
                    Lender view
                  </h3>
                  <p className="text-sm text-navy">{report.sections.lender_view}</p>
                  {notes("lender_view")}
                </section>
                {report.sections.borrower_situation ? (
                  <section aria-labelledby="situation-heading" className="space-y-1">
                    <h3 id="situation-heading" className="text-base text-navy">
                      The borrower&apos;s situation
                    </h3>
                    <p className="text-sm text-navy">{report.sections.borrower_situation}</p>
                    {notes("borrower_situation")}
                  </section>
                ) : null}
                <ReportOptions options={report.sections.options} onOpenPassage={setPassageId} notes={notes("options")} />
                <Scenarios scenarios={report.sections.scenarios} />
                <BulletSection id="missing-heading" title="Missing information" items={report.sections.missing_information} notes={notes("missing_information")} />
                <BulletSection id="compliance-heading" title="Compliance points" items={report.sections.compliance_points} notes={notes("compliance_points")} />
                <BulletSection id="review-heading" title="Items for human review" items={report.sections.items_for_human_review} notes={notes("items_for_human_review")} />
                <BulletSection id="facts-heading" title="Facts to check" items={report.sections.facts_to_check} />
                <GuidelineReferences references={report.sections.guideline_references} onOpenPassage={setPassageId} />
                <Removals removals={data.removals} />
                {report.sections.note ? <p className="text-xs text-muted-foreground">{report.sections.note}</p> : null}
              </section>

              <ReviewPanel review={data.review} onReturn={onReturn} />

              <SignOffBar
                waiting={reviewWaiting}
                holdCaseId={caseId ?? undefined}
                signOffs={data.sign_offs}
                reportStatus={report.status}
                blocked={outOfDate ? "The report is out of date. Run research and report again, then record your review." : undefined}
                onSignOff={onSignOff}
              />
            </>
          )}
        </>
      )}

      <PassagePanel open={passageId !== null} onOpenChange={(open) => !open && setPassageId(null)} passageId={passageId} />
    </div>
  );
}
