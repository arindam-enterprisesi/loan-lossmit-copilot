"use client";

import { useCallback, useEffect, useState } from "react";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorNotice } from "@/components/shared/error-notice";
import { CardsSkeleton } from "@/components/shared/skeletons";
import { Button } from "@/components/ui/button";
import { listPipelineEvents } from "@/lib/api";
import { formatDateTime, humanize } from "@/lib/format";
import type { PipelineEvent } from "@/lib/pipeline-types";

const PAGE = 20;
const WHO: Record<string, string> = { loss_mitigation: "Loss mitigation specialist", lm_specialist: "Loss mitigation specialist", admin: "Administrator", worker: "System", agent: "Agent", user: "A person" };
const messageOf = (e: unknown): string => (e instanceof Error ? e.message : "Could not load the event log.");

/**
 * What people, stages and agents did on the case, newest first, a page at a time. `version` changes whenever
 * the case moves on, and the log is read again from the top.
 */
export function EventLog({ caseId, version }: { caseId: string; version: string }) {
  const [events, setEvents] = useState<PipelineEvent[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  const load = useCallback(async () => {
    try {
      const page = await listPipelineEvents(caseId, null, PAGE);
      setEvents(page.events);
      setCursor(page.next_cursor);
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  }, [caseId]);

  useEffect(() => {
    void load();
  }, [load, version]);

  const more = async () => {
    setLoadingMore(true);
    try {
      const page = await listPipelineEvents(caseId, cursor, PAGE);
      setEvents((shown) => [...(shown ?? []), ...page.events]);
      setCursor(page.next_cursor);
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setLoadingMore(false);
    }
  };

  return (
    <section aria-labelledby="log-heading" className="space-y-3">
      <h2 id="log-heading" className="text-lg">
        Event log
      </h2>
      {error ? <ErrorNotice message={error} onRetry={() => void (events ? more() : load())} /> : null}
      {events === null ? (
        error ? null : (
          <CardsSkeleton count={2} label="Loading the event log" />
        )
      ) : events.length === 0 ? (
        <EmptyState title="No events yet">What people, stages and agents do on this case is listed here.</EmptyState>
      ) : (
        <>
          <ul aria-label="Events" className="divide-y rounded-xl border bg-card text-sm">
            {events.map((e, i) => (
              <li key={`${e.at}-${e.action}-${e.item.id ?? ""}-${i}`} className="flex flex-wrap items-baseline justify-between gap-3 px-4 py-2">
                <span className="text-navy">{e.summary}</span>
                <span className="text-xs text-muted-foreground">
                  {WHO[e.actor.role] ?? humanize(e.actor.role)} · {formatDateTime(e.at)}
                </span>
              </li>
            ))}
          </ul>
          {cursor ? (
            <Button size="sm" variant="outline" onClick={() => void more()} disabled={loadingMore}>
              {loadingMore ? "Loading…" : "Show older events"}
            </Button>
          ) : null}
        </>
      )}
    </section>
  );
}
