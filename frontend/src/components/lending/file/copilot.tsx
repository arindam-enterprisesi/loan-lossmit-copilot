"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { humanize } from "@/lib/format";
import type { MemoCondition, StaffFile } from "@/lib/lending";
import { Pill, Section, closed, day } from "../parts";
import type { PartProps } from "../file-screen";

const STAGE: Record<string, string> = {
  planning: "The supervisor is planning the research",
  researching: "Reading the policy and trying other terms",
  reviewing: "Looking for gaps in the research",
  merging: "Putting the research together",
  writing: "Writing the memo",
  checking: "The critic is checking it",
  redrafting: "Redrafting",
  guardrails: "Running the code checks",
  report: "Saving the memo",
};
const AGENT: Record<string, string> = {
  supervisor: "Supervisor",
  guideline_researcher: "Policy researcher",
  whatif_analyst: "What-if analyst",
  researcher: "Research merged by code",
  writer: "Writer",
  critic: "Critic",
};
const INPUT = "rounded-md border px-2 py-1 text-xs";

export const copilotRunning = (file: StaffFile | null) =>
  file?.agents_job?.status === "queued" || file?.agents_job?.status === "running";

function Heading({ children }: { children: React.ReactNode }) {
  return <h3 className="text-sm font-bold text-navy">{children}</h3>;
}

function Condition({ condition, open, locked, act, busy }: Pick<PartProps, "act" | "busy"> & { condition: MemoCondition; open: boolean; locked: boolean }) {
  const [met, setMet] = useState("");
  const accepted = condition.decision === "accepted" || condition.decision === "edited";
  const [text, setText] = useState(condition.edited_text ?? condition.text);
  const [reason, setReason] = useState("");
  const decide = (decision: "accepted" | "edited" | "rejected") =>
    act(`memo/conditions/${condition.id}`, {
      decision,
      text: decision === "edited" ? text : null,
      reason: reason || null,
    });
  return (
    <li className="space-y-1 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className={condition.decision === "rejected" ? "line-through" : ""}>{condition.edited_text ?? condition.text}</span>
        <Pill tone={condition.decision === "pending" ? "watch" : "plain"}>{humanize(condition.decision)}</Pill>
        <span className="text-xs text-muted-foreground">
          {condition.source === "user" ? "Added by" : "Suggested by the copilot"}
          {condition.source === "user" ? ` ${condition.by}` : condition.by ? ` · ${condition.by}` : ""}
        </span>
      </div>
      {condition.edited_text ? <div className="text-xs text-muted-foreground">Copilot wrote: {condition.text}</div> : null}
      {condition.reason ? <div className="text-xs text-muted-foreground">Reason: {condition.reason}</div> : null}
      {open && condition.source === "agent" ? (
        <div className="flex flex-wrap items-center gap-1">
          <input aria-label={`New wording for: ${condition.text}`} className={`${INPUT} w-96`} value={text} onChange={(e) => setText(e.target.value)} />
          <input aria-label={`Reason for: ${condition.text}`} placeholder="Reason (to edit or reject)" className={`${INPUT} w-52`} value={reason} onChange={(e) => setReason(e.target.value)} />
          <Button size="sm" variant="outline" disabled={busy} onClick={() => decide("accepted")}>
            Accept
          </Button>
          <Button size="sm" variant="outline" disabled={busy || !reason.trim() || !text.trim() || text === condition.text} onClick={() => decide("edited")}>
            Save edit
          </Button>
          <Button size="sm" variant="outline" disabled={busy || !reason.trim()} onClick={() => decide("rejected")}>
            Reject
          </Button>
        </div>
      ) : null}
      {condition.met ? (
        <div className="text-xs">
          <Pill tone="good">Met</Pill> {condition.met.note}
          <span className="text-muted-foreground">
            {" "}· {condition.met.by}, {day(condition.met.at)}
          </span>
        </div>
      ) : accepted && !locked ? (
        <div className="flex flex-wrap items-center gap-1">
          <input aria-label={`How it was met: ${condition.edited_text ?? condition.text}`} placeholder="How was it met?" className={`${INPUT} w-96`} value={met} onChange={(e) => setMet(e.target.value)} />
          <Button size="sm" variant="outline" disabled={busy || !met.trim()} onClick={() => act(`memo/conditions/${condition.id}/met`, { text: met })}>
            Mark as met
          </Button>
        </div>
      ) : null}
    </li>
  );
}

/** The personal loan underwriting copilot: its run, the memo it drafted and the sign-off. */
export function Copilot({ file, act, busy }: PartProps) {
  const [note, setNote] = useState("");
  const [own, setOwn] = useState("");
  const report = file.report;
  const job = file.agents_job;
  const running = copilotRunning(file);
  const locked = closed(file.case.status);
  const open = !locked && report?.status === "draft";
  const narrative = report?.sections.narrative;
  const references = report?.sections.policy_references ?? [];
  const scenarios = report?.sections.what_if_scenarios ?? [];

  return (
    <Section
      title="Underwriting copilot"
      note="A supervisor plans, agents read the credit policy and try other terms, a writer drafts the memo, and a critic and code check it. You sign it off and record the outcome."
    >
      {locked ? null : (
        <Button size="sm" disabled={busy || running} onClick={() => act("memo")}>
          {report ? "Run it again" : "Run the underwriting copilot"}
        </Button>
      )}
      {running && job ? (
        <div role="status" className="space-y-1 text-sm">
          <div>{STAGE[job.stage ?? ""] ?? "Starting"}…</div>
          <progress className="h-2 w-full max-w-md" max={1} value={job.progress ?? 0} />
        </div>
      ) : null}
      {job?.status === "failed" ? <p className="text-sm text-danger">{job.error}</p> : null}

      {report ? (
        <>
          <p className="text-sm">
            Credit memo, version {report.version} <Pill tone={report.status === "signed_off" ? "good" : "plain"}>{humanize(report.status)}</Pill>{" "}
            {report.current ? null : <Pill tone="watch">The file has changed. Run it again.</Pill>}
          </p>
          {narrative ? (
            <div className="space-y-2 text-sm">
              <p>{narrative.summary}</p>
              {(
                [
                  ["Supported by the file", narrative.strengths],
                  ["To review", narrative.points_to_review],
                  ["Could ask the borrower", narrative.questions],
                ] as const
              ).map(([title, items]) =>
                items.length ? (
                  <div key={title}>
                    <Heading>{title}</Heading>
                    <ul className="list-disc pl-5">
                      {items.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </div>
                ) : null,
              )}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No written narrative for this version. The figures and checks are the memo.</p>
          )}

          <div>
            <Heading>Conditions</Heading>
            <p className="text-xs text-muted-foreground">Before Proceed: accept or reject each one, and mark each accepted one as met.</p>
            {report.conditions.length ? (
              <ul className="divide-y text-sm">
                {report.conditions.map((c) => (
                  <Condition key={c.id} condition={c} open={Boolean(open)} locked={locked} act={act} busy={busy} />
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">None.</p>
            )}
            {open ? (
              <div className="flex flex-wrap gap-1 pt-1">
                <input aria-label="Your own condition" placeholder="Add your own condition" className={`${INPUT} w-96`} value={own} onChange={(e) => setOwn(e.target.value)} />
                <Button size="sm" variant="outline" disabled={busy || !own.trim()} onClick={async () => (await act("memo/conditions", { text: own })) && setOwn("")}>
                  Add
                </Button>
              </div>
            ) : null}
          </div>

          {references.length ? (
            <div>
              <Heading>What the policy says</Heading>
              <ul className="space-y-1 text-sm">
                {references.map((r) => (
                  <li key={r.passage_id}>
                    {r.summary} <span className="text-xs text-muted-foreground">[{r.source}]</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {scenarios.length ? (
            <div>
              <Heading>Other terms tried</Heading>
              <p className="text-xs text-muted-foreground">For information. Any revised terms are yours to set.</p>
              {scenarios.map((s) => (
                <div key={s.label + s.explanation} className="mt-2 text-sm">
                  <div className="font-semibold">{humanize(s.label)}</div>
                  <p>{s.explanation}</p>
                  <ul className="text-xs text-muted-foreground">
                    {s.figures.map((f) => (
                      <li key={f.ref}>
                        {humanize(f.ref.split(".").pop() ?? f.ref)}: {f.value} ({f.working})
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          ) : null}

          {report.agents.length ? (
            <div className="flex flex-wrap gap-1">
              {report.agents.map((a, i) => (
                <Pill key={`${a.agent}-${i}`} tone={a.status === "failed" ? "bad" : "plain"}>
                  {AGENT[a.agent] ?? humanize(a.agent)}
                  {a.status === "failed" ? " (not available)" : ""}
                </Pill>
              ))}
            </div>
          ) : null}

          {report.sign_offs.map((s) => (
            <p key={s.at} className="text-xs text-muted-foreground">
              {humanize(s.stage)} sign-off by {s.by}: {humanize(s.outcome)}, {day(s.at)}
              {s.note ? ` · ${s.note}` : ""}
            </p>
          ))}
          {!locked && !running && report.status !== "signed_off" && report.current ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" disabled={busy} onClick={() => act("memo/sign-off", { note: note || null })}>
                Sign off
              </Button>
              <input aria-label="Sign-off note" placeholder="Note (needed to return)" className={INPUT} value={note} onChange={(e) => setNote(e.target.value)} />
              {report.status === "in_review" ? (
                <Button size="sm" variant="outline" disabled={busy || !note.trim()} onClick={() => act("memo/sign-off", { returned: true, note })}>
                  Return it
                </Button>
              ) : null}
            </div>
          ) : null}
        </>
      ) : running ? null : (
        <p className="text-sm text-muted-foreground">No memo yet.</p>
      )}
    </Section>
  );
}
