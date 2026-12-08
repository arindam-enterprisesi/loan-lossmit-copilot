"use client";

import { useEffect, useRef, useState } from "react";
import { Pill } from "@/components/lending/parts";
import type { Change, Guard } from "@/lib/policy-lab";

export const SELECT = "rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-sm";

export interface Draft {
  name: string;
  changes: Change[];
  origin?: "manual" | "advisor" | "copilot";
}

/** A plain table that scrolls sideways on a narrow screen. */
export function Grid({ head, rows, label }: { head: React.ReactNode[]; rows: React.ReactNode[][]; label: string }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label={label} className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            {head.map((cell, i) => (
              <th key={i} className="py-1.5 pr-4 font-semibold">
                {cell}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b last:border-0 align-top">
              {row.map((cell, j) => (
                <td key={j} className="py-1.5 pr-4">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const GUARD: Record<Guard["state"], [string, string]> = {
  within: ["good", "Within the guard"],
  broken: ["bad", "Guard broken"],
  not_enough_evidence: ["watch", "Not enough evidence"],
};

export function GuardPill({ state }: { state: Guard["state"] }) {
  const [tone, words] = GUARD[state];
  return <Pill tone={tone}>{words}</Pill>;
}

/** A bar for a count out of a total. The width is only drawing; the figures shown are the server's. */
export function Bar({ label, count, total }: { label: string; count: number; total: number }) {
  return (
    <div className="grid grid-cols-[11rem_1fr_4rem] items-center gap-2 text-sm">
      <span>{label}</span>
      <span className="h-3 rounded bg-accent">
        <span className="block h-3 rounded bg-teal" style={{ width: `${total ? (count / total) * 100 : 0}%` }} />
      </span>
      <span className="text-right tabular-nums">{count.toLocaleString("en-US")}</span>
    </div>
  );
}

export const message = (error: unknown) => (error instanceof Error ? error.message : "Something went wrong.");

/** Runs one action at a time and keeps its error. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

/** Asks again every few seconds while the work is still queued or running. */
export function usePoll(waiting: boolean, again: () => void, every = 3000) {
  const latest = useRef(again);
  latest.current = again;
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => latest.current(), every);
    return () => clearInterval(timer);
  }, [waiting, every]);
}

export function download(name: string, content: string, type = "text/plain") {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
