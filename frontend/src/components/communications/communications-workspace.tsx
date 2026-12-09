"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { HoldNotice } from "@/components/compliance/hold-notice";
import { RunProgress } from "@/components/copilot/run-progress";
import { SELECT_CLASS } from "@/components/documents/select-class";
import { ErrorNotice } from "@/components/shared/error-notice";
import { FlagChip } from "@/components/shared/flag-chip";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { createDraft, editDraftSection, getDraft, listDrafts, regenerateDraftSection, releaseDraft, reviewDraft } from "@/lib/api";
import { DRAFT_AUDIENCE, DRAFT_LABEL, DRAFT_ORDER, draftJobLabel, STATE_LABEL, STATE_TONE } from "@/lib/drafts";
import type { Draft, DraftList, DraftType } from "@/lib/drafts-types";
import { jobActive } from "@/lib/pipeline";
import type { Case } from "@/lib/types";
import { useJobPoll } from "@/lib/use-job";
import { DraftPanel } from "./draft-panel";

const messageOf = (e: unknown, fallback: string): string => (e instanceof Error ? e.message : fallback);

/**
 * The communications of one case: what can be drafted now, and the draft being worked on. The letters are
 * sent outside the system; this screen records who reviewed and released which version.
 */
export function CommunicationsWorkspace({ cases }: { cases: Case[] }) {
  const [caseId, setCaseId] = useState(cases[0]?.id ?? "");
  const [list, setList] = useState<DraftList | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [copyText, setCopyText] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  /** Why the last action was refused. The screen stays as it was. */
  const [refusal, setRefusal] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  /** What is on screen: an answer that arrives for anything else is dropped. */
  const shown = useRef({ caseId, draftId: null as string | null });

  const show = useCallback((next: Draft) => {
    shown.current.draftId = next.id;
    setDraft(next);
    setJobId(next.job && jobActive(next.job) ? next.job.id : null);
  }, []);

  const refresh = useCallback(
    async (id: string, draftId: string | null) => {
      try {
        const [nextList, nextDraft] = await Promise.all([listDrafts(id), draftId ? getDraft(id, draftId) : null]);
        if (shown.current.caseId !== id || shown.current.draftId !== draftId) return;
        setList(nextList);
        setLoadError(null);
        if (nextDraft) show(nextDraft);
      } catch (e) {
        if (shown.current.caseId === id) setLoadError(messageOf(e, "Could not load the communications."));
      }
    },
    [show],
  );

  const clearDraft = () => {
    setDraft(null);
    setCopyText(null);
    setRefusal(null);
    setJobId(null);
    setBusy(false);
  };

  useEffect(() => {
    shown.current = { caseId, draftId: null };
    setList(null);
    setLoadError(null);
    clearDraft();
    if (caseId) void refresh(caseId, null);
  }, [caseId, refresh]);

  const { job, error: askError } = useJobPoll(jobId, () => {
    setJobId(null);
    void refresh(shown.current.caseId, shown.current.draftId);
  });

  const open = async (draftId: string) => {
    clearDraft();
    shown.current.draftId = draftId;
    await refresh(caseId, draftId);
  };

  /** Runs one action. A refusal is shown and the screen is read again, so it shows what is true. */
  const act = async (what: () => Promise<void>, fallback: string): Promise<boolean> => {
    setBusy(true);
    setRefusal(null);
    try {
      await what();
      return true;
    } catch (e) {
      setRefusal(messageOf(e, fallback));
      await refresh(shown.current.caseId, shown.current.draftId);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const write = (type: DraftType) =>
    act(async () => {
      const accepted = await createDraft(caseId, type);
      clearDraft();
      shown.current.draftId = accepted.draft_id;
      await refresh(caseId, accepted.draft_id);
    }, "Could not start the draft.");

  const changed = async (next: Draft) => {
    setCopyText(null);
    show(next);
    await refresh(shown.current.caseId, next.id);
  };

  const actions = draft && {
    save: (sectionId: string, text: string) =>
      act(async () => changed(await editDraftSection(caseId, draft.id, sectionId, text, draft.version ?? 0)), "Could not save the section."),
    regenerate: (sectionId: string) =>
      void act(async () => {
        const started = await regenerateDraftSection(caseId, draft.id, sectionId);
        setCopyText(null);
        setJobId(started.id);
        await refresh(caseId, draft.id);
      }, "Could not draft the section again."),
    review: () => void act(async () => changed(await reviewDraft(caseId, draft.id, draft.version ?? 0)), "Could not record the review."),
    release: () =>
      void act(async () => {
        const released = await releaseDraft(caseId, draft.id, draft.version ?? 0);
        await changed(released.draft);
        setCopyText(released.copy_text);
      }, "Could not record the release."),
  };

  const running = jobId !== null || Boolean(draft?.writing);
  const failure = draft && !running && draft.job?.status === "failed" ? (draft.job.error ?? "The draft was not written.") : null;

  return (
    <div className="space-y-6">
      <label className="flex w-fit flex-col gap-1 text-xs font-semibold text-muted-foreground">
        Case
        <select className={SELECT_CLASS} value={caseId} onChange={(e) => setCaseId(e.target.value)}>
          {cases.map((c) => (
            <option key={c.id} value={c.id}>
              {c.title}
            </option>
          ))}
        </select>
      </label>

      {loadError ? <ErrorNotice message={loadError} onRetry={() => void refresh(caseId, shown.current.draftId)} /> : null}

      {!list ? (
        loadError ? null : (
          <CardsSkeleton count={3} label="Loading the communications" />
        )
      ) : (
        <>
          <p role="note" className="text-sm text-muted-foreground">
            {list.notice} Letters go out through your own systems.
          </p>
          <ul aria-label="Communications" className="grid gap-4 md:grid-cols-3">
            {DRAFT_ORDER.map((type) => {
              const info = list.types.find((t) => t.type === type);
              const held = list.drafts.find((d) => d.type === type);
              return (
                <li key={type} data-testid={`type-${type}`} className="flex flex-col gap-2 rounded-xl border bg-card p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold text-navy">{DRAFT_LABEL[type]}</h2>
                    {held ? <FlagChip tone={STATE_TONE[held.state]}>{STATE_LABEL[held.state]}</FlagChip> : null}
                    {held?.out_of_date ? <FlagChip tone="warning">Out of date</FlagChip> : null}
                  </div>
                  <p className="text-xs text-muted-foreground">{DRAFT_AUDIENCE[type]}</p>
                  {info && !info.available ? <p className="text-sm text-navy">Not available yet: {info.reason}</p> : null}
                  <div className="mt-auto flex flex-wrap gap-2">
                    {held ? (
                      <Button size="sm" variant="outline" onClick={() => void open(held.id)} aria-label={`Open ${DRAFT_LABEL[type]}`}>
                        Open
                      </Button>
                    ) : null}
                    <Button
                      size="sm"
                      onClick={() => void write(type)}
                      disabled={busy || running || !info?.available}
                      aria-label={`${held ? "Draft again" : "Draft"}: ${DRAFT_LABEL[type]}`}
                    >
                      {held ? "Draft again" : "Draft"}
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
          <p className="text-xs text-muted-foreground">Drafting again writes every written section anew from the case as it now stands. Earlier versions are kept.</p>

          {refusal ? <ErrorNotice message={refusal} /> : null}
          {running ? (
            <RunProgress
              job={job ?? draft?.job ?? null}
              hasPreviousReport={false}
              askFailed={Boolean(askError)}
              label={draftJobLabel(job ?? draft?.job ?? null)}
              note="Code puts in the facts and the fixed text; the drafter writes the rest, and code checks it."
            />
          ) : null}
          {failure ? <ErrorNotice message={failure} /> : null}

          {draft && actions ? (
            <DraftPanel
              key={draft.id}
              draft={draft}
              busy={busy || running}
              copyText={copyText}
              actions={actions}
              hold={
                draft.release_blockers.includes("on_hold") ? (
                  <HoldNotice
                    caseId={caseId}
                    step="release"
                    draftType={draft.type}
                    version={draft.version ?? 0}
                    onOverridden={() => {
                      setRefusal(null);
                      void refresh(caseId, draft.id);
                    }}
                  />
                ) : null
              }
            />
          ) : null}
        </>
      )}
    </div>
  );
}
