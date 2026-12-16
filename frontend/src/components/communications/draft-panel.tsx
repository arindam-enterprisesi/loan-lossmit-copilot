"use client";

import { useEffect, useState, type ReactNode } from "react";
import { FlagChip } from "@/components/shared/flag-chip";
import { Button } from "@/components/ui/button";
import { BLOCKER_TEXT, checkLabel, DRAFT_LABEL, NOT_SENT, ORIGIN_LABEL, STATE_LABEL, STATE_TONE } from "@/lib/drafts";
import type { Draft, DraftCheck, DraftSection } from "@/lib/drafts-types";

const when = (iso: string): string => new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });

export interface DraftActions {
  save: (sectionId: string, text: string) => Promise<boolean>;
  regenerate: (sectionId: string) => void;
  review: () => void;
  release: () => void;
}

interface DraftPanelProps {
  draft: Draft;
  /** A request is on its way, or the draft is being written: nothing else may be changed meanwhile. */
  busy: boolean;
  /** The text of the release just recorded, to copy. */
  copyText: string | null;
  actions: DraftActions;
  /** The timing hold on this release, with its override. */
  hold?: ReactNode;
}

/**
 * One draft: every section in order, what the checks found beside it, and what a person may do. Code wrote
 * the fixed text and the lists; only the sections written for the draft can be changed.
 */
export function DraftPanel({ draft, busy, copyText, actions, hold }: DraftPanelProps) {
  /** Sections with text that has not been saved. */
  const [unsaved, setUnsaved] = useState<ReadonlySet<string>>(new Set());
  const mark = (id: string, dirty: boolean) =>
    setUnsaved((held) => {
      if (held.has(id) === dirty) return held;
      const next = new Set(held);
      if (dirty) next.add(id);
      else next.delete(id);
      return next;
    });

  const reviewed = draft.state === "reviewed" || draft.state === "released";
  const releasable = draft.release_blockers.length === 0 && unsaved.size === 0;

  return (
    <section aria-labelledby="draft-heading" data-testid="draft" className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="draft-heading" className="text-lg">
          {DRAFT_LABEL[draft.type]}
        </h2>
        <FlagChip tone={STATE_TONE[draft.state]}>{STATE_LABEL[draft.state]}</FlagChip>
        {draft.version ? <span className="text-xs text-muted-foreground">Version {draft.version}</span> : null}
        {draft.template ? (
          <span className="text-xs text-muted-foreground">
            Template {draft.template.id} v{draft.template.version} ({draft.template.label})
          </span>
        ) : null}
      </div>

      <p role="note" className="rounded-xl border border-gold/50 bg-gold/10 px-4 py-3 text-sm text-navy">
        {NOT_SENT} {draft.borrower_facing ? "This one is addressed to the borrower." : "This one is internal."}
      </p>

      {draft.out_of_date ? (
        <p data-testid="draft-out-of-date" className="rounded-xl border-2 border-gold/60 bg-gold/10 px-4 py-3 text-sm font-semibold text-navy">
          Out of date: {BLOCKER_TEXT.out_of_date}
        </p>
      ) : null}

      {draft.sections.map((s) => (
        <SectionView
          key={`${draft.id}:${s.id}`}
          section={s}
          checks={draft.check_results.filter((c) => c.section === s.id)}
          busy={busy}
          onDirty={(dirty) => mark(s.id, dirty)}
          actions={actions}
        />
      ))}

      {draft.version ? (
        <div className="space-y-2 rounded-xl border bg-card p-4">
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="outline" onClick={actions.review} disabled={busy || reviewed || unsaved.size > 0}>
              Mark reviewed
            </Button>
            <Button onClick={actions.release} disabled={busy || !releasable}>
              Record release
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">A review or a release records that you did that to this version. Neither is a decision.</p>
          {unsaved.size > 0 ? <p className="text-sm text-navy">Save your changes first: a review covers only saved text.</p> : null}
          {draft.release_blockers.length > 0 ? (
            <ul aria-label="Why a release cannot be recorded yet" className="list-disc space-y-1 pl-5 text-sm text-navy">
              {draft.release_blockers.map((b) => (
                <li key={b}>{BLOCKER_TEXT[b]}</li>
              ))}
            </ul>
          ) : null}
          {hold}
          {copyText !== null ? <CopyBox text={copyText} /> : null}
        </div>
      ) : null}

      {draft.actions.length > 0 ? (
        <div className="space-y-1">
          <h3 className="text-sm font-semibold text-navy">Reviews and releases</h3>
          <ul aria-label="Reviews and releases" className="space-y-1 text-sm text-navy">
            {draft.actions.map((a) => (
              <li key={`${a.kind}:${a.version}:${a.at}`} className="flex flex-wrap items-center gap-2">
                <span>
                  {a.kind === "released" ? "Release recorded" : "Reviewed"}: version {a.version}, {when(a.at)}
                </span>
                <FlagChip tone={a.current ? "success" : "neutral"}>{a.current ? "Covers this draft" : "Made on earlier text or facts"}</FlagChip>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {draft.history.length > 0 ? (
        <details className="rounded-xl border bg-card p-4 text-sm text-navy">
          <summary className="cursor-pointer font-semibold">Version history ({draft.history.length})</summary>
          <ol aria-label="Version history" className="mt-2 space-y-1">
            {[...draft.history].reverse().map((v) => (
              <li key={v.version}>
                Version {v.version}: {ORIGIN_LABEL[v.origin]}, {when(v.at)}
              </li>
            ))}
          </ol>
        </details>
      ) : null}
    </section>
  );
}

interface SectionViewProps {
  section: DraftSection;
  checks: DraftCheck[];
  busy: boolean;
  onDirty: (dirty: boolean) => void;
  actions: DraftActions;
}

function SectionView({ section, checks, busy, onDirty, actions }: SectionViewProps) {
  const [text, setText] = useState(section.text);
  const [saving, setSaving] = useState(false);
  // A new version of this section replaces what is in the box; a change elsewhere leaves it alone.
  useEffect(() => setText(section.text), [section.text]);

  const dirty = section.editable && text.trim() !== section.text;
  useEffect(() => onDirty(dirty), [dirty]); // eslint-disable-line react-hooks/exhaustive-deps

  const tooLong = section.max_chars !== null && text.length > section.max_chars;
  const save = async () => {
    setSaving(true);
    await actions.save(section.id, text.trim());
    setSaving(false);
  };

  return (
    <article data-testid={`section-${section.id}`} className="space-y-2 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-navy">{section.title}</h3>
        <FlagChip tone={section.editable ? "info" : "neutral"}>{section.editable ? "Written for this draft" : "Inserted by the system"}</FlagChip>
      </div>
      {section.editable ? (
        <>
          <textarea
            aria-label={section.title}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm text-navy outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
          />
          <div className="flex flex-wrap items-center gap-3">
            <Button size="sm" onClick={() => void save()} disabled={busy || saving || !dirty || tooLong || text.trim() === ""} aria-label={`Save ${section.title}`}>
              Save
            </Button>
            <Button size="sm" variant="outline" onClick={() => actions.regenerate(section.id)} disabled={busy || saving} aria-label={`Draft ${section.title} again`}>
              Draft again
            </Button>
            {section.max_chars !== null ? (
              <span className={tooLong ? "text-xs font-semibold text-danger" : "text-xs text-muted-foreground"}>
                {text.length} of {section.max_chars} characters
              </span>
            ) : null}
          </div>
        </>
      ) : (
        <p className="whitespace-pre-wrap text-sm text-navy">{section.text}</p>
      )}
      {checks.length > 0 ? (
        <ul aria-label={`Checks on ${section.title}`} className="space-y-1">
          {checks.map((c) => (
            <li key={`${c.check}:${c.detail}`} className="flex flex-wrap items-center gap-2 text-sm text-navy">
              <FlagChip tone={c.flagged ? "danger" : "neutral"}>{c.flagged ? "Unresolved" : "Put right on a second writing"}</FlagChip>
              <span>
                {checkLabel(c)}: {c.detail}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}

function CopyBox({ text }: { text: string }) {
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  };
  return (
    <div data-testid="copy-box" className="space-y-2 border-t pt-3">
      <p className="text-sm font-semibold text-navy">Release recorded. {NOT_SENT}</p>
      <textarea aria-label="Text to copy" readOnly value={text} rows={8} className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm text-navy" />
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" variant="outline" onClick={() => void copy()}>
          Copy text
        </Button>
        <span role="status" className="text-xs text-muted-foreground">
          {copied === "yes" ? "Copied." : copied === "no" ? "Could not copy. Select the text and copy it." : ""}
        </span>
      </div>
    </div>
  );
}
