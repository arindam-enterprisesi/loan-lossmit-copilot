"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback } from "react";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { Pill, Section, useLoad } from "@/components/lending/parts";
import { portalApi, type Kind } from "@/lib/lending";

const CHOICES: { kind: Kind; title: string; text: string }[] = [
  { kind: "personal_loan", title: "Personal loan", text: "Barbados, in Barbados dollars." },
  { kind: "mortgage", title: "Mortgage", text: "A home loan in the United States." },
  { kind: "hardship", title: "Help with my mortgage payments", text: "For a mortgage you already have." },
];

/** The borrower's own applications, and a way to start one. */
export function PortalHome() {
  const router = useRouter();
  const load = useCallback(() => portalApi.list(), []);
  const { data, error, setError, reload } = useLoad(load);

  const start = async (kind: Kind) => {
    try {
      const made = await portalApi.start(kind);
      router.push(`/apply/${made.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
    }
  };

  return (
    <div className="space-y-5">
      {error ? <ErrorNotice message={error} onRetry={data === null ? reload : undefined} /> : null}
      <Section title="Your applications">
        {data === null ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : data.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">You have not started anything yet.</p>
        ) : (
          <ul className="divide-y">
            {data.items.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <Link href={`/apply/${a.id}`} className="font-semibold text-teal underline">
                  {a.label} · {a.case_ref}
                </Link>
                <Pill>{a.status_label}</Pill>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <Section title="Start something new">
        <div className="grid gap-3 sm:grid-cols-3">
          {CHOICES.map((c) => (
            <div key={c.kind} className="flex flex-col gap-2 rounded-lg border p-3">
              <div className="font-semibold text-navy">{c.title}</div>
              <p className="flex-1 text-xs text-muted-foreground">{c.text}</p>
              <Button size="sm" onClick={() => start(c.kind)}>
                Start
              </Button>
            </div>
          ))}
        </div>
      </Section>
    </div>
  );
}
