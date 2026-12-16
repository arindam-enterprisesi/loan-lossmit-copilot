"use client";

import { useCallback, useEffect, useState } from "react";
import { cn } from "@/lib/utils";

/** A titled block of a screen. */
export function Section({ title, note, children, className }: { title: string; note?: string; children: React.ReactNode; className?: string }) {
  return (
    <section aria-label={title} className={cn("rounded-xl border bg-card p-5", className)}>
      <h2 className="text-base font-bold text-navy">{title}</h2>
      {note ? <p className="mt-0.5 text-xs text-muted-foreground">{note}</p> : null}
      <div className="mt-3 space-y-3">{children}</div>
    </section>
  );
}

const TONE: Record<string, string> = {
  good: "border-success/40 bg-success/10",
  watch: "border-gold/60 bg-gold/10",
  bad: "border-danger/40 bg-danger/10",
  plain: "border-border bg-accent",
};

export function Pill({ children, tone = "plain" }: { children: React.ReactNode; tone?: keyof typeof TONE | string }) {
  return <span className={cn("inline-block rounded-full border px-2 py-0.5 text-xs font-semibold text-navy", TONE[tone])}>{children}</span>;
}

export const FIELD = "w-full rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-sm";

export function Labelled({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <label className={cn("block space-y-1", className)}>
      <span className="text-xs font-semibold text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

export const day = (iso: string) => iso.slice(0, 10);

/** A finished file takes no more changes from staff. */
export const closed = (status: string) => status === "outcome_recorded" || status === "withdrawn";

/** Loads something once, and again on `reload`. The screens show their own errors. */
export function useLoad<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      setData(await load());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load this page.");
    }
  }, [load]);
  useEffect(() => {
    reload();
  }, [reload]);
  return { data, setData, error, setError, reload };
}
