"use client";

import { useCallback } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ErrorNotice } from "@/components/shared/error-notice";
import { LANE_LABEL, staffApi, type CaseRow } from "@/lib/lending";
import { CaseTable } from "./case-table";
import { Section, useLoad } from "./parts";

const ORDER = ["information_missing", "outside_policy", "exceptions_to_review", "no_exceptions_found"];

/** Personal loan files, grouped by what the policy checks found. Code sets the group. */
export function QueueScreen() {
  const load = useCallback(() => staffApi.cases("personal_loan"), []);
  const { data, error, reload } = useLoad(load);
  const rows = data?.items ?? [];
  const open = rows.filter((r) => r.status !== "outcome_recorded");
  const groups: [string, CaseRow[]][] = [
    ...ORDER.map((lane): [string, CaseRow[]] => [LANE_LABEL[lane], open.filter((r) => r.lane === lane)]),
    ["Not yet checked", open.filter((r) => !r.lane)],
    ["Outcome recorded", rows.filter((r) => r.status === "outcome_recorded")],
  ];

  return (
    <div className="space-y-5">
      <PageHeader title="Personal Banking" description="Personal loan applications (Barbados, BBD). Limits are illustrative." />
      {error ? <ErrorNotice message={error} onRetry={reload} /> : null}
      {data && rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No applications yet. A borrower applies from the sign-in page.</p>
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
