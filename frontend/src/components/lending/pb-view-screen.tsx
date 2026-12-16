"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";
import { ErrorNotice } from "@/components/shared/error-notice";
import { staffApi } from "@/lib/lending";
import { FileScreen } from "./file-screen";
import { FIELD, Labelled, useLoad } from "./parts";
import type { CaseView } from "./pb-nav";

/** One menu entry of Personal Banking: pick an application, see that part of it. */
export function PersonalBankingViewScreen({ view }: { view: CaseView }) {
  const router = useRouter();
  const pathname = usePathname();
  const asked = useSearchParams().get("case");
  const load = useCallback(() => staffApi.cases("personal_loan"), []);
  const { data, error, reload } = useLoad(load);

  if (error) return <ErrorNotice message={error} onRetry={reload} />;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (!data.items.length) return <p className="text-sm text-muted-foreground">No applications yet.</p>;
  const chosen = data.items.find((r) => r.id === asked) ?? data.items[0];

  return (
    <div className="space-y-5">
      <Labelled label="Application" className="max-w-md">
        <select className={FIELD} value={chosen.id} onChange={(e) => router.replace(`${pathname}?case=${e.target.value}`)}>
          {data.items.map((r) => (
            <option key={r.id} value={r.id}>
              {r.case_ref} · {r.borrower_names.join(", ") || r.title}
            </option>
          ))}
        </select>
      </Labelled>
      <FileScreen key={chosen.id} caseId={chosen.id} view={view} />
    </div>
  );
}
