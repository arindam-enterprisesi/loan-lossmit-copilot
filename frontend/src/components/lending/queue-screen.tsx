"use client";

import { useCallback, useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ErrorNotice } from "@/components/shared/error-notice";
import { LANE_LABEL, staffApi, type CaseRow } from "@/lib/lending";
import { CaseTable } from "./case-table";
import { FIELD, Section, useLoad } from "./parts";

const ORDER = ["information_missing", "outside_policy", "exceptions_to_review", "no_exceptions_found"];

/** True when the borrower's name (as the table shows it) or the case reference contains the text. */
export function matchesSearch(row: CaseRow, query: string): boolean {
  const text = query.trim().toLowerCase();
  if (!text) return true;
  const name = row.borrower_names.join(", ") || row.title;
  return `${name} ${row.case_ref}`.toLowerCase().includes(text);
}

/** Personal loan files, grouped by what the policy checks found. Code sets the group. */
export function QueueScreen() {
  const load = useCallback(() => staffApi.cases("personal_loan"), []);
  const { data, error, reload } = useLoad(load);
  const [query, setQuery] = useState("");
  const all = data?.items ?? [];
  const rows = all.filter((r) => matchesSearch(r, query));
  const open = rows.filter((r) => r.status !== "outcome_recorded");
  const groups: [string, CaseRow[]][] = [
    ...ORDER.map((lane): [string, CaseRow[]] => [LANE_LABEL[lane], open.filter((r) => r.lane === lane)]),
    ["Not yet checked", open.filter((r) => !r.lane)],
    ["Outcome recorded", rows.filter((r) => r.status === "outcome_recorded")],
  ];

  return (
    <div className="space-y-5">
      <PageHeader title="Cases" description="Personal loan applications (Barbados, BBD). Limits are illustrative." />
      {error ? <ErrorNotice message={error} onRetry={reload} /> : null}
      {data && all.length === 0 ? (
        <p className="text-sm text-muted-foreground">No applications yet. A borrower applies from the sign-in page.</p>
      ) : null}
      {all.length > 0 ? (
        <input
          type="search"
          aria-label="Search cases by borrower name"
          placeholder="Search by borrower name or case reference"
          className={`${FIELD} max-w-sm`}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      ) : null}
      {all.length > 0 && rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No cases match “{query.trim()}”.</p>
      ) : null}
      {groups
        .filter(([, list]) => list.length)
        .map(([title, list]) => (
          <Section key={title} title={`${title} (${list.length})`}>
            <CaseTable rows={list} />
          </Section>
        ))}
    </div>
  );
}
