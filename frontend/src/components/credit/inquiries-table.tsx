import { FlagChip } from "@/components/shared/flag-chip";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { CreditAnalysis } from "@/lib/credit-types";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";
import { LineLink } from "./line-link";

/**
 * Who looked at the report, and when, with the new account opened near each inquiry. "No new account found" is
 * said as it is: it is something to look at, not a finding about the borrower.
 */
export function InquiriesTable({ analysis, pillarSlug }: { analysis: CreditAnalysis; pillarSlug: string }) {
  if (analysis.inquiries.length === 0) {
    return <p className="rounded-xl border bg-card px-4 py-3 text-sm text-muted-foreground">No inquiries were found on the report.</p>;
  }
  return (
    <div className="rounded-xl border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Creditor</TableHead>
            <TableHead>Date</TableHead>
            <TableHead>Window</TableHead>
            <TableHead>New account</TableHead>
            <TableHead>Report</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {analysis.inquiries.map((i) => (
            <TableRow key={i.id} data-testid={`inquiry-${i.id}`} className={cn(i.in_window && !i.matched_account && "bg-gold/10")}>
              <TableCell className="align-top font-semibold text-navy">{i.creditor}</TableCell>
              <TableCell className="whitespace-nowrap align-top">{formatDate(i.inquired_on)}</TableCell>
              <TableCell className="align-top">
                <FlagChip tone={i.in_window ? "info" : "neutral"}>{i.in_window ? "Within the window" : "Outside the window"}</FlagChip>
              </TableCell>
              <TableCell className="align-top whitespace-normal">
                {i.matched_account ? (
                  <FlagChip tone="success">{`Matched: ${i.matched_account}`}</FlagChip>
                ) : (
                  <FlagChip tone={i.in_window ? "warning" : "neutral"}>No new account found</FlagChip>
                )}
              </TableCell>
              <TableCell className="align-top text-xs text-muted-foreground">
                <LineLink documentId={analysis.document_id} caseId={analysis.case_id} pillarSlug={pillarSlug} lineIds={i.line_ids} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
