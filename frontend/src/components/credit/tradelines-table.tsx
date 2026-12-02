import { FlagChip } from "@/components/shared/flag-chip";
import { ShowWorkingDrawer } from "@/components/shared/show-working-drawer";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { accountTypeLabel, barWidth, creditFigureText, hasPastDue, hasRemark, lateCounts } from "@/lib/credit";
import type { CreditAnalysis, CreditFigure, CreditTradeline } from "@/lib/credit-types";
import { formatDate, formatMoney } from "@/lib/format";
import { workingEvidence } from "@/lib/income";
import { cn } from "@/lib/utils";
import { LineLink } from "./line-link";

interface TradelinesTableProps {
  analysis: CreditAnalysis;
  pillarSlug: string;
}

function Working({ title, figure, analysis, pillarSlug }: { title: string; figure: CreditFigure; analysis: CreditAnalysis; pillarSlug: string }) {
  return (
    <ShowWorkingDrawer
      title={title}
      steps={figure.working}
      evidence={workingEvidence(figure.evidence, pillarSlug, analysis.case_id)}
      triggerAriaLabel={`Show working for ${title}`}
    />
  );
}

/**
 * Every account on the report, with its balance, limit and payment, a utilization bar for revolving accounts,
 * and the late payments. The figures are the backend's, with their working. A flag or a bar over the review
 * level is a prompt to look at the account, not a decision about it.
 */
export function TradelinesTable({ analysis, pillarSlug }: TradelinesTableProps) {
  if (analysis.tradelines.length === 0) {
    return <p className="rounded-xl border bg-card px-4 py-3 text-sm text-muted-foreground">No accounts were found on the report.</p>;
  }
  return (
    <div className="rounded-xl border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Account</TableHead>
            <TableHead className="text-right">Balance and limit</TableHead>
            <TableHead className="text-right">Monthly payment</TableHead>
            <TableHead>Utilization</TableHead>
            <TableHead>Late payments</TableHead>
            <TableHead>Report</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {analysis.tradelines.map((t: CreditTradeline) => {
            const late = lateCounts(t);
            return (
              <TableRow key={t.id} data-testid={`tradeline-${t.id}`} className={cn((t.utilization_over_review_level || t.late_in_lookback || t.derogatory) && "bg-gold/10")}>
                <TableCell className="align-top whitespace-normal">
                  <div className="font-semibold text-navy">{t.creditor}</div>
                  <div className="text-xs text-muted-foreground">
                    {accountTypeLabel(t.account_type)}
                    {t.ownership ? ` · ${t.ownership}` : ""}
                    {t.opened_on ? ` · opened ${formatDate(t.opened_on)}` : ""}
                    {t.status ? ` · ${t.status}` : ""}
                  </div>
                  {hasRemark(t.remarks) ? <div className="text-xs text-muted-foreground">Remarks: {t.remarks}</div> : null}
                  {hasPastDue(t.past_due) ? <div className="text-xs font-semibold text-danger">Past due: {formatMoney(t.past_due)}</div> : null}
                  {t.derogatory ? (
                    <div className="mt-1">
                      <FlagChip tone="danger">Derogatory</FlagChip>
                    </div>
                  ) : null}
                </TableCell>
                <TableCell className="whitespace-nowrap text-right align-top font-mono text-navy">
                  {formatMoney(t.balance)}
                  {t.credit_limit ? <div className="text-xs text-muted-foreground">of {formatMoney(t.credit_limit)}</div> : null}
                </TableCell>
                <TableCell className="whitespace-nowrap text-right align-top font-mono text-navy">{formatMoney(t.monthly_payment)}</TableCell>
                <TableCell className="align-top whitespace-normal">
                  {t.utilization ? (
                    <div className="w-40 space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-navy">{creditFigureText(t.utilization)}</span>
                        <Working title={`Utilization of ${t.creditor}`} figure={t.utilization} analysis={analysis} pillarSlug={pillarSlug} />
                      </div>
                      <div
                        role="meter"
                        aria-label={`${t.creditor} utilization`}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={barWidth(t.utilization)}
                        aria-valuetext={creditFigureText(t.utilization)}
                        className="h-2 w-full overflow-hidden rounded-full bg-border"
                      >
                        <div
                          className={cn("h-full rounded-full", t.utilization_over_review_level ? "bg-gold" : "bg-teal")}
                          style={{ width: `${barWidth(t.utilization)}%` }}
                        />
                      </div>
                      {t.utilization_over_review_level ? <FlagChip tone="warning">Above the review level</FlagChip> : null}
                    </div>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
                <TableCell className="align-top whitespace-normal">
                  {late.length > 0 ? (
                    <div className="space-y-1">
                      <div className="text-navy">{late.join(", ")}</div>
                      {t.last_late_on ? (
                        <div className="text-xs text-muted-foreground">
                          Last late {formatDate(t.last_late_on)}
                          {t.months_since_last_late ? `, ${creditFigureText(t.months_since_last_late)} before the report` : ""}
                        </div>
                      ) : null}
                      <div className="flex flex-wrap items-center gap-2">
                        {t.late_in_lookback ? <FlagChip tone="warning">Within the lookback</FlagChip> : null}
                        {t.months_since_last_late ? (
                          <Working title={`Months since the last late payment on ${t.creditor}`} figure={t.months_since_last_late} analysis={analysis} pillarSlug={pillarSlug} />
                        ) : null}
                      </div>
                    </div>
                  ) : (
                    <span className="text-muted-foreground">None</span>
                  )}
                </TableCell>
                <TableCell className="align-top text-xs text-muted-foreground">
                  <LineLink documentId={analysis.document_id} caseId={analysis.case_id} pillarSlug={pillarSlug} lineIds={t.line_ids} />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
