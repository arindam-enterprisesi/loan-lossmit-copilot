import Link from "next/link";
import { LANE_LABEL, type CaseRow } from "@/lib/lending";
import { Pill, day } from "./parts";
import { casePath } from "./pb-nav";

export const productLabel = (row: Pick<CaseRow, "product" | "pillar">) =>
  row.product === "personal_loan" ? "Personal loan" : row.pillar === "loss_mitigation" ? "Loss mitigation" : "Mortgage";

/** Cases from any copilot. Each row opens the case page. */
export function CaseTable({ rows, lanes = false }: { rows: CaseRow[]; lanes?: boolean }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">Nothing here yet.</p>;
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-xs text-muted-foreground">
          <th className="py-1">Case</th>
          <th>Borrower</th>
          <th>Product</th>
          <th>Status</th>
          {lanes ? <th>Policy checks</th> : null}
          <th>Open flags</th>
          <th>Last activity</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.id} className="border-b last:border-0">
            <td className="py-1.5">
              <Link href={casePath(row.id, row.case_ref)} className="font-semibold text-teal underline">
                {row.case_ref}
              </Link>
            </td>
            <td>{row.borrower_names.join(", ") || row.title}</td>
            <td>{productLabel(row)}</td>
            <td>
              <Pill>{row.status_label}</Pill>
            </td>
            {lanes ? <td>{row.lane ? LANE_LABEL[row.lane] : "—"}</td> : null}
            <td>{row.open_flags ?? 0}</td>
            <td>{day(row.last_activity_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
