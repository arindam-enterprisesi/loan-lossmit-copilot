"use client";

import { useCallback, useEffect, useState } from "react";
import { FIELD, Labelled, Pill, Section, day } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { policyLab, type Proposal, type ProposalSummary, type Report } from "@/lib/policy-lab";
import { Grid, GuardGrid, PeriodGrid, download, message, useAction, usePoll } from "./shared";

const STATE: Record<ProposalSummary["state"], [string, string]> = {
  draft: ["plain", "Draft"],
  submitted: ["watch", "Waiting for review"],
  accepted: ["good", "Change accepted"],
  not_accepted: ["bad", "Not accepted"],
  returned: ["watch", "Returned for revision"],
};

export function ReviewsTab({ proposalId, onSelect, datasetId }: {
  proposalId: string | null;
  onSelect: (id: string) => void;
  datasetId: string | null;
}) {
  const [items, setItems] = useState<ProposalSummary[] | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    policyLab.proposals().then((r) => setItems(r.items)).catch((e) => setError(message(e)));
    if (proposalId) policyLab.proposal(proposalId).then(setProposal).catch((e) => setError(message(e)));
  }, [proposalId]);
  useEffect(() => {
    setProposal(null);
    setError(null);
    load();
  }, [load]);
  usePoll(proposal?.reports.at(-1)?.narrative.status === "queued", load);

  return (
    <div className="space-y-4">
      {error ? <ErrorNotice message={error} onRetry={load} /> : null}
      <Section title="Proposed changes">
        {items?.length ? (
          <Grid
            label="Proposed changes"
            head={["Number", "Title", "State", "Author", "Reviewer", "Date"]}
            rows={items.map((p) => [
              <button key="c" type="button" className="font-semibold text-teal underline" onClick={() => onSelect(p.id)}>{p.code}</button>,
              p.title,
              <Pill key="s" tone={STATE[p.state][0]}>{STATE[p.state][1]}</Pill>,
              p.author,
              p.reviewer ?? "—",
              day(p.at),
            ])}
          />
        ) : (
          <p className="text-sm text-muted-foreground">Nothing proposed yet.</p>
        )}
      </Section>
      {proposal ? <One proposal={proposal} datasetId={datasetId} onChanged={(next) => { setProposal(next); load(); }} onSelect={onSelect} /> : null}
    </div>
  );
}

function One({ proposal, datasetId, onChanged, onSelect }: {
  proposal: Proposal;
  datasetId: string | null;
  onChanged: (next: Proposal) => void;
  onSelect: (id: string) => void;
}) {
  const { busy, error, run } = useAction();
  const [note, setNote] = useState("");
  const [seen, setSeen] = useState<string[]>([]);
  const [exported, setExported] = useState<Awaited<ReturnType<typeof policyLab.exportChange>> | null>(null);
  useEffect(() => {
    setExported(null);
    setNote("");
    setSeen([]);
  }, [proposal.id]);
  const report = proposal.reports.at(-1);
  const changes = proposal.changes.map((c) => ({ parameter_id: c.parameter_id, value: c.to }));
  const review = (action: "accept" | "do_not_accept" | "return") => run(async () => onChanged(await policyLab.review(proposal.id, action, note, seen)));
  const guards = proposal.guard_review ?? { blocking: [], to_acknowledge: [], needs_evidence: false };
  const open = proposal.state === "draft" || proposal.state === "submitted";
  const unseen = guards.to_acknowledge.some((g) => !seen.includes(g.id));

  return (
    <>
      <Section title={`${proposal.code}: ${proposal.title}`}>
        <p>
          <Pill tone={STATE[proposal.state][0]}>{STATE[proposal.state][1]}</Pill>{" "}
          {guards.needs_evidence ? <Pill tone="watch">Needs more evidence</Pill> : null}
        </p>
        {open && guards.blocking.length ? (
          <div className="rounded-lg border border-destructive p-3 text-sm" role="alert">
            <p className="font-semibold">This change cannot be accepted: a portfolio limit is not met.</p>
            {guards.blocking.map((g) => <p key={g.id}>{g.title}: {g.words}</p>)}
          </div>
        ) : null}
        {proposal.out_of_date ? <p className="text-sm"><Pill tone="bad">The policy has changed since this was tested</Pill></p> : null}
        <ul className="text-sm">
          {proposal.changes.map((c) => (
            <li key={c.parameter_id}>{c.name} ({c.parameter_id}): {c.from_shown} → <strong>{c.to_shown}</strong></li>
          ))}
        </ul>
        {proposal.rationale ? <p className="text-sm">{proposal.rationale}</p> : null}
        {proposal.review_note ? <p className="text-sm">Reviewer&apos;s note: {proposal.review_note}</p> : null}
        {error ? <ErrorNotice message={error} /> : null}
        <div className="flex flex-wrap gap-2">
          {proposal.state === "draft" ? (
            <>
              <Button
                variant="outline"
                disabled={busy || !datasetId}
                onClick={() =>
                  run(async () => {
                    const tested = await policyLab.runBacktest(datasetId as string, [{ name: proposal.title, changes }]);
                    onChanged(await policyLab.report(proposal.id, tested.id));
                  })
                }
              >
                {report ? "Test again and rewrite the report" : "Test and write the report"}
              </Button>
              <Button disabled={busy || !proposal.report_is_current} onClick={() => run(async () => onChanged(await policyLab.submit(proposal.id)))}>
                Submit for review
              </Button>
            </>
          ) : null}
          {proposal.state === "returned" || proposal.state === "not_accepted" ? (
            <Button variant="outline" disabled={busy} onClick={() => run(async () => onSelect((await policyLab.createProposal({ title: proposal.title, changes, revises: proposal.id })).id))}>
              Make a revision
            </Button>
          ) : null}
          {proposal.state === "accepted" ? (
            <Button disabled={busy} onClick={() => run(async () => setExported(await policyLab.exportChange(proposal.id)))}>
              Export the change
            </Button>
          ) : null}
        </div>
        {proposal.state === "submitted" && !proposal.may_review ? (
          <p className="text-sm text-muted-foreground">A second person must review this. Sign in as someone who did not write or submit it.</p>
        ) : null}
        {proposal.may_review ? (
          <div className="space-y-2 rounded-lg border p-3">
            {guards.to_acknowledge.length ? (
              <fieldset className="space-y-1 text-sm">
                <legend className="font-semibold">Guards not passed. To accept, tick each and say why in your note.</legend>
                {guards.to_acknowledge.map((g) => (
                  <label key={g.id} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={seen.includes(g.id)}
                      onChange={(e) => setSeen(e.target.checked ? [...seen, g.id] : seen.filter((id) => id !== g.id))}
                    />
                    {g.title}: {g.words}
                  </label>
                ))}
              </fieldset>
            ) : null}
            <Labelled label="Your note (needed)">
              <textarea className={FIELD} rows={3} aria-label="Review note" value={note} onChange={(e) => setNote(e.target.value)} />
            </Labelled>
            <div className="flex flex-wrap gap-2">
              <Button disabled={busy || !note.trim() || unseen || guards.blocking.length > 0} onClick={() => review("accept")}>Accept change</Button>
              <Button variant="outline" disabled={busy || !note.trim()} onClick={() => review("do_not_accept")}>Do not accept</Button>
              <Button variant="outline" disabled={busy || !note.trim()} onClick={() => review("return")}>Return for revision</Button>
            </div>
            <p className="text-xs text-muted-foreground">Accepting records your review. It does not change the policy in force.</p>
          </div>
        ) : null}
        {exported ? (
          <div className="space-y-2">
            <ul className="list-disc pl-5 text-sm">
              {exported.notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
            <div className="flex flex-wrap gap-2">
              {Object.entries(exported.files).map(([name, content]) => (
                <Button key={name} size="sm" variant="outline" onClick={() => download(name, content, "text/yaml")}>Download {name}</Button>
              ))}
            </div>
            <pre className="overflow-x-auto rounded-lg bg-accent p-3 text-xs">{exported.diff}</pre>
          </div>
        ) : null}
      </Section>
      {report ? <ImpactReport report={report} code={proposal.code} /> : null}
      <Section title="History">
        <ul className="text-sm">
          {proposal.history.map((h, i) => (
            <li key={i}>
              {day(h.at)} · {h.by} · {h.action.replace("policy_proposal.", "").replaceAll("_", " ")}
              {h.reason ? ` — ${h.reason}` : ""}
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}

function ImpactReport({ report, code }: { report: Report; code: string }) {
  const { content, narrative } = report;
  return (
    <Section title={`Impact report, version ${report.version}`} note={`${code} · ${day(report.at)} · ${content.dataset.name}`}>
      <div className="flex justify-end print:hidden">
        <Button size="sm" variant="outline" onClick={() => window.print()}>Print</Button>
      </div>
      {narrative.status === "queued" ? <p className="text-sm text-muted-foreground">The summary is being written…</p> : null}
      {narrative.status === "not_available" ? <p className="text-sm text-muted-foreground">Summary not available. {narrative.reason} The figures below stand.</p> : null}
      {narrative.status === "ready" ? (
        <div className="space-y-2 text-sm">
          <p>{narrative.summary}</p>
          {(["benefits", "risks"] as const).map((kind) => (
            <div key={kind}>
              <p className="font-semibold text-navy">{kind === "benefits" ? "Benefits" : "Risks"}</p>
              <ul className="list-disc pl-5">
                {narrative[kind]?.map((p) => (
                  <li key={p.text}>{p.text} <span className="text-muted-foreground">{p.metric_ids.join(", ")}</span></li>
                ))}
              </ul>
            </div>
          ))}
          <p className="text-xs text-muted-foreground">Written by AI from the figures below and checked by code. A person reviews it.</p>
        </div>
      ) : null}
      <Grid label="Report figures" head={["ID", "Measure", "Today", "Proposed"]} rows={content.metrics.map((m) => [m.id, m.label, m.today, m.proposed])} />
      <Grid label="Report rules" head={["Rule", "Today", "Proposed"]} rows={content.rules.map((r) => [`${r.title} (${r.rule_id})`, r.today, r.proposed])} />
      <GuardGrid label="Report guards" guards={content.guards} />
      <PeriodGrid label="Report periods" periods={content.periods} />
      <div className="text-sm">
        <p className="font-semibold text-navy">Limitations</p>
        <ul className="list-disc pl-5">
          {content.limitations.map((l) => <li key={l}>{l}</li>)}
        </ul>
      </div>
    </Section>
  );
}
