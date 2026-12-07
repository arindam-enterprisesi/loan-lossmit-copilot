"use client";

import Link from "next/link";
import { useCallback } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ErrorNotice } from "@/components/shared/error-notice";
import { humanize } from "@/lib/format";
import { LANE_LABEL, staffApi, type Dashboard } from "@/lib/lending";
import { CaseTable } from "./case-table";
import { Pill, Section, useLoad } from "./parts";
import { casePath } from "./pb-nav";

const OPEN_AT: Record<string, string> = {
  mortgage_underwriting: "/underwriting",
  loss_mitigation: "/loss-mitigation",
  personal_loan: "/personal-banking",
};

function Counts({ values, label }: { values: Record<string, number>; label: (key: string) => string }) {
  const entries = Object.entries(values);
  if (!entries.length) return <p className="text-xs text-muted-foreground">None yet.</p>;
  return (
    <dl className="space-y-0.5 text-sm">
      {entries.map(([key, n]) => (
        <div key={key} className="flex justify-between">
          <dt>{label(key)}</dt>
          <dd className="font-semibold">{n}</dd>
        </div>
      ))}
    </dl>
  );
}

/** What the policy checks found across personal loan files, and the portfolio limits. */
function PersonalBankingSummary({ summary }: { summary: Dashboard["personal_banking"] }) {
  return (
    <>
    <div className="grid gap-4 lg:grid-cols-3">
      <Section title="Personal loan policy checks">
        <Counts values={summary.lanes} label={(k) => LANE_LABEL[k] ?? k} />
      </Section>
      <Section title="Outcomes recorded">
        <Counts values={summary.outcomes} label={humanize} />
      </Section>
      <Section title="Debt ratio spread">
        <Counts
          values={Object.fromEntries(summary.portfolio.debt_ratio_spread.map((b) => [b.band, b.files]))}
          label={(k) => k}
        />
      </Section>
    </div>
    <Section title="Portfolio limits" note="From credit policy §5, illustrative. Arrears and loss triggers cannot be checked: there is no repayment data.">
      <ul className="space-y-1 text-sm">
        {summary.portfolio.limits.map((l) => (
          <li key={l.label} className="flex flex-wrap items-center gap-2">
            <Pill tone={l.value === null || l.limit === null ? "plain" : l.over ? "bad" : "good"}>
              {l.value === null || l.limit === null ? "Cannot check" : l.over ? "Above the limit" : "Within the limit"}
            </Pill>
            {l.label}: {l.value ?? "—"}
            {l.working ? <span className="text-muted-foreground">({l.working})</span> : null}
            <span className="text-muted-foreground">limit {l.limit ?? "not set"}</span>
          </li>
        ))}
      </ul>
    </Section>
    </>
  );
}

/** Every copilot at a glance. Amounts in different currencies are never added together. */
export function DashboardScreen() {
  const load = useCallback(() => staffApi.dashboard(), []);
  const { data, error, reload } = useLoad(load);

  return (
    <div className="space-y-5">
      <PageHeader title="Home" description="Mortgage and Personal Banking together. People record every outcome." />
      {error ? <ErrorNotice message={error} onRetry={reload} /> : null}
      {!data && !error ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
      {data ? (
        <>
          <div className="grid gap-4 lg:grid-cols-3">
            {data.cards.map((card) => (
              <Section key={card.key} title={card.label} note={`Amounts in ${card.currency}`}>
                <div className="flex items-baseline gap-4">
                  <div>
                    <div className="text-3xl font-bold text-teal">{card.total}</div>
                    <div className="text-xs text-muted-foreground">cases</div>
                  </div>
                  <div>
                    <div className="text-3xl font-bold text-navy">{card.needing_attention}</div>
                    <div className="text-xs text-muted-foreground">waiting on us</div>
                  </div>
                </div>
                <Counts values={card.by_status} label={(k) => k} />
                {card.oldest_waiting ? (
                  <p className="text-xs">
                    Longest waiting:{" "}
                    <Link href={casePath(card.oldest_waiting.id, card.oldest_waiting.case_ref)} className="font-semibold text-teal underline">
                      {card.oldest_waiting.case_ref}
                    </Link>{" "}
                    ({card.oldest_waiting.days} days)
                  </p>
                ) : null}
                <Link href={OPEN_AT[card.key]} className="text-sm font-semibold text-teal underline">
                  Open
                </Link>
              </Section>
            ))}
          </div>
          <PersonalBankingSummary summary={data.personal_banking} />
          <Section title="Recent cases">
            <CaseTable rows={data.recent} />
          </Section>
        </>
      ) : null}
    </div>
  );
}

/** The Personal Banking copilot's own dashboard. */
export function PersonalBankingDashboard() {
  const load = useCallback(() => staffApi.dashboard(), []);
  const { data, error, reload } = useLoad(load);
  const card = data?.cards.find((c) => c.key === "personal_loan");

  return (
    <div className="space-y-5">
      <PageHeader title="Dashboard" description="Personal loans (Barbados, BBD). Limits are illustrative." />
      {error ? <ErrorNotice message={error} onRetry={reload} /> : null}
      {!data && !error ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
      {data && card ? (
        <>
          <Section title="Applications">
            <div className="flex items-baseline gap-8">
              <div>
                <div className="text-3xl font-bold text-teal">{card.total}</div>
                <div className="text-xs text-muted-foreground">cases</div>
              </div>
              <div>
                <div className="text-3xl font-bold text-navy">{card.needing_attention}</div>
                <div className="text-xs text-muted-foreground">waiting on us</div>
              </div>
            </div>
            <Counts values={card.by_status} label={(k) => k} />
          </Section>
          <PersonalBankingSummary summary={data.personal_banking} />
          <Section title="Recent applications">
            <CaseTable rows={data.recent.filter((r) => r.product === "personal_loan")} />
          </Section>
        </>
      ) : null}
    </div>
  );
}
