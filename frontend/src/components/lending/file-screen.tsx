"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { formatMoney, humanize } from "@/lib/format";
import { LANE_LABEL, staffApi, type StaffFile } from "@/lib/lending";
import { productLabel } from "./case-table";
import { PB_NAV, casePath, type CaseView } from "./pb-nav";
import { Pill, Section, day, useLoad } from "./parts";
import { AssessmentSection } from "./file/assessment";
import { Checks, Exceptions, RevisedTerms } from "./file/underwriting";
import { Copilot, copilotRunning } from "./file/copilot";
import { Contact, LoanMatch, Outcomes } from "./file/records";

/** Runs one action on the file and shows the file as the server now has it. */
export type Act = (action: string, body?: unknown) => Promise<boolean>;

export interface PartProps {
  file: StaffFile;
  act: Act;
  busy: boolean;
}

function Documents({ file, act, busy, reload, onError }: PartProps & { reload: () => void; onError: (m: string) => void }) {
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const locked = file.case.status === "outcome_recorded";
  const upload = async (picked: File | undefined) => {
    if (!picked) return;
    try {
      await staffApi.upload(file.case.id, picked);
      reload();
    } catch (e) {
      onError(e instanceof Error ? e.message : "The upload did not work.");
    }
  };
  return (
    <Section title="Documents" note="A file set aside is kept, and left out of every check.">
      {file.still_needed.some((n) => !n.provided) ? (
        <p className="text-sm">
          Still needed: {file.still_needed.filter((n) => !n.provided).map((n) => n.label).join(", ")}.
        </p>
      ) : null}
      <ul className="divide-y text-sm">
        {file.documents.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>
              <Link href={`${casePath(file.case.id, file.case.case_ref)}/${d.id}`} className="font-semibold text-teal underline">
                {d.file_name}
              </Link>
              <span className="text-muted-foreground">
                {" "}· {d.type ? humanize(d.type) : "Type not known"} · {humanize(d.status)} · from {d.supplied_by}
              </span>
            </span>
            {d.set_aside ? (
              <Pill>Set aside: {d.set_aside_reason}</Pill>
            ) : locked ? null : (
              <span className="flex gap-1">
                <input
                  aria-label={`Reason to set aside ${d.file_name}`}
                  placeholder="Reason"
                  className="w-40 rounded-md border px-2 py-0.5 text-xs"
                  value={reasons[d.id] ?? ""}
                  onChange={(e) => setReasons({ ...reasons, [d.id]: e.target.value })}
                />
                <Button size="sm" variant="outline" disabled={busy || !reasons[d.id]?.trim()} onClick={() => act(`documents/${d.id}/set-aside`, { text: reasons[d.id] })}>
                  Set aside
                </Button>
              </span>
            )}
          </li>
        ))}
      </ul>
      {locked ? null : (
        <label className="block text-xs text-muted-foreground">
          Add a file the borrower sent another way
          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg"
            className="mt-1 block text-sm"
            onChange={(e) => {
              upload(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
      )}
    </Section>
  );
}

function Declared({ file }: { file: StaffFile }) {
  const application = file.application;
  if (!application) return null;
  return (
    <Section title="What the borrower told us" note={application.submitted_at ? `Submitted ${day(application.submitted_at)}` : "Not submitted yet"}>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {application.amount ? (
          <Row label={`Amount (${file.case.currency})`} value={formatMoney(application.amount)} />
        ) : null}
        {application.term_months ? <Row label="Months" value={String(application.term_months)} /> : null}
        {application.purpose ? <Row label="Purpose" value={humanize(application.purpose)} /> : null}
        {Object.entries(application.answers).map(([key, value]) => (
          <Row key={key} label={humanize(key)} value={show(value)} />
        ))}
      </dl>
    </Section>
  );
}

function show(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) {
    if (!value.length) return "None";
    return value
      .map((item) => Object.entries(item as Record<string, unknown>).map(([k, v]) => `${humanize(k)} ${String(v)}`).join(", "))
      .join("; ");
  }
  return value === null || value === "" ? "—" : String(value);
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3 border-b py-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right">{value}</dd>
    </div>
  );
}

/** The page of one case, whichever copilot it belongs to. A Personal Banking menu entry shows one
 * part of it (`view`). */
export function FileScreen({ caseId, view = "all" }: { caseId: string; view?: CaseView }) {
  const load = useCallback(() => staffApi.file(caseId), [caseId]);
  const { data: file, setData, error, setError, reload } = useLoad<StaffFile>(load);
  const [busy, setBusy] = useState(false);

  const act: Act = async (action, body) => {
    setBusy(true);
    setError(null);
    try {
      setData(await staffApi.act(caseId, action, body));
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  // While the copilot runs in the background, look again every few seconds.
  const running = copilotRunning(file);
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(reload, 3000);
    return () => clearTimeout(timer);
  }, [running, file, reload]);

  if (!file) {
    return error ? <ErrorNotice message={error} onRetry={reload} /> : <p className="text-sm text-muted-foreground">Loading…</p>;
  }
  const personal = file.case.product === "personal_loan";
  const hardship = file.case.pillar === "loss_mitigation";
  const parts = { file, act, busy };
  const shows = (part: CaseView) => view === "all" || view === part;
  const who = `${file.case.case_ref} · ${file.case.borrower_names.join(", ") || file.case.title}`;
  const unchecked = !file.assessment && ["affordability", "checks", "revised-terms", "underwriting-copilot"].includes(view);

  return (
    <div className="space-y-5">
      <PageHeader
        title={view === "all" ? who : (PB_NAV.find((n) => n.slug === view)?.label ?? who)}
        description={view === "all" ? `${productLabel(file.case)} · ${file.case.currency}` : who}
        actions={
          <>
            <Pill>{file.case.status_label}</Pill>
            {file.assessment ? <Pill tone={file.assessment.lane === "no_exceptions_found" ? "good" : "watch"}>{LANE_LABEL[file.assessment.lane]}</Pill> : null}
            <Button size="sm" variant="outline" onClick={reload}>
              Refresh
            </Button>
          </>
        }
      />
      {error ? <ErrorNotice message={error} /> : null}

      {!personal ? (
        <Section title="Work on this case" note={`Choose ${file.case.case_ref} on the screen you open.`}>
          <div className="flex flex-wrap gap-4 text-sm font-semibold text-teal underline">
            {(hardship
              ? [["pipeline", "Pipeline"], ["hardship-budget", "Hardship and budget"], ["recommendation", "Recommendation"], ["communications", "Communications"]]
              : [["document-intelligence", "Document intelligence"], ["income-analysis", "Income analysis"], ["assets-liabilities", "Assets and liabilities"], ["underwriting-copilot", "Underwriting copilot"]]
            ).map(([slug, label]) => (
              <Link key={slug} href={`/${hardship ? "loss-mitigation" : "underwriting"}/${slug}`}>
                {label}
              </Link>
            ))}
          </div>
        </Section>
      ) : null}

      {hardship ? <LoanMatch {...parts} /> : null}
      {unchecked ? <p className="text-sm text-muted-foreground">This application has not been checked yet.</p> : null}
      {shows("documents") ? (
        <>
          <Declared file={file} />
          <Documents {...parts} reload={reload} onError={setError} />
        </>
      ) : null}
      {file.assessment ? (
        <>
          {shows("affordability") ? <AssessmentSection assessment={file.assessment} /> : null}
          {shows("checks") ? (
            <>
              <Checks {...parts} />
              <Exceptions {...parts} />
            </>
          ) : null}
          {shows("revised-terms") ? <RevisedTerms {...parts} onError={setError} /> : null}
          {shows("underwriting-copilot") ? <Copilot {...parts} /> : null}
        </>
      ) : null}
      {file.application && shows("messages") ? <Contact {...parts} /> : null}
      {!hardship && shows("underwriting-copilot") ? <Outcomes {...parts} /> : null}
    </div>
  );
}
