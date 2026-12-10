"use client";

import Link from "next/link";
import { useState } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { Section } from "@/components/lending/parts";
import type { A2uiAction } from "@/lib/a2ui";
import { A2uiMessages } from "./surface";
import { SAMPLES } from "./samples";

/**
 * The answer cards of the Assistant on made-up data, so the styles can be looked at without a model.
 * They are the messages the server sends, drawn by the same code. Pressing a button shows the
 * question it would ask; nothing is sent anywhere from this page.
 */
export function SamplesScreen() {
  const [asked, setAsked] = useState<string | null>(null);
  const onAction = (action: A2uiAction) => setAsked(action.userMessage ?? null);

  return (
    <div className="space-y-5">
      <PageHeader
        title="Assistant answer cards"
        description="Some answers come with a card. The assistant looks things up and code makes the data from what was found. A fixed template, or a model choosing from the same data, lays the card out, and this app draws it. The data on this page is made up."
        actions={
          <Link href="/assistant" className="text-sm font-semibold text-teal underline">
            Back to the Assistant
          </Link>
        }
      />
      {asked ? (
        <p role="status" className="rounded-lg border bg-accent px-3 py-2 text-sm">
          In the Assistant, that button would ask: <strong>{asked}</strong>
        </p>
      ) : null}
      {SAMPLES.map((sample) => (
        <Section key={sample.title} title={sample.title}>
          <p className="text-xs text-muted-foreground" data-testid="layout-note">
            {sample.layout === "model"
              ? "Laid out by the model: it picked these components from the catalog, and code supplied every figure."
              : "Laid out by a fixed template: this is what is shown when the model is off or its layout fails a check."}
          </p>
          <div className="rounded-lg border bg-accent p-3 text-sm">
            <div className="text-xs font-semibold text-muted-foreground">You</div>
            <p className="mt-1">{sample.question}</p>
          </div>
          <div className="rounded-lg border p-3 text-sm">
            <div className="text-xs font-semibold text-muted-foreground">Assistant</div>
            <p className="mt-1">{sample.answer}</p>
            <A2uiMessages messages={sample.messages} onAction={onAction} />
          </div>
          <details className="text-xs">
            <summary className="cursor-pointer font-semibold text-teal">The message the server sends</summary>
            <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-panel p-3">{JSON.stringify(sample.messages, null, 2)}</pre>
          </details>
        </Section>
      ))}
    </div>
  );
}
