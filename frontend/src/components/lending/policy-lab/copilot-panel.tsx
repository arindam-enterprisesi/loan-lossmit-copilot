"use client";

import { useState } from "react";
import { FIELD } from "@/components/lending/parts";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { policyLab, type Citation } from "@/lib/policy-lab";
import { useAction, type Draft } from "./shared";

const EXAMPLES = [
  "Which rules stop the most applications?",
  "What if the debt service ratio line were 42%?",
  "Which applications missed only by the exposure limit?",
];

interface Turn {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
}

export function CopilotPanel({ datasetId, backtestId, onUse }: { datasetId: string | null; backtestId: string | null; onUse: (draft: Draft) => void }) {
  const [open, setOpen] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const { busy, error, run } = useAction();

  const ask = (text: string) =>
    run(async () => {
      if (!datasetId) return;
      const earlier = turns.slice(-6).map(({ role, content }) => ({ role, content: content.slice(0, 4000) }));
      const reply = await policyLab.ask({ question: text, dataset_id: datasetId, backtest_id: backtestId, earlier });
      setTurns((before) => [...before, { role: "user", content: text }, { role: "assistant", content: reply.answer, citations: reply.citations }]);
      setQuestion("");
    });

  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>Ask the copilot</Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent className="data-[side=right]:sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>Policy copilot</SheetTitle>
            <p className="text-xs text-muted-foreground">Reads and tests only; it changes nothing. This chat is not saved.</p>
          </SheetHeader>
          <div className="flex-1 space-y-3 overflow-y-auto px-4 text-sm">
            {!datasetId ? <p>Choose data on the Data tab first.</p> : null}
            {datasetId && !turns.length
              ? EXAMPLES.map((example) => (
                  <button key={example} type="button" className="block text-left text-teal underline" onClick={() => ask(example)}>{example}</button>
                ))
              : null}
            {turns.map((turn, i) => (
              <div key={i} className={turn.role === "user" ? "rounded-lg bg-accent p-2" : ""}>
                <p className="whitespace-pre-wrap">{turn.content}</p>
                {turn.citations?.map((c, j) =>
                  c.type === "challenger" ? (
                    <Button
                      key={j}
                      size="sm"
                      variant="outline"
                      className="mt-1 mr-1"
                      onClick={() => {
                        onUse({ name: "From the copilot", origin: "copilot", changes: c.changes ?? [] });
                        setOpen(false);
                      }}
                    >
                      Open as challenger: {c.changes?.map((x) => `${x.parameter_id} ${x.value}`).join(", ")}
                    </Button>
                  ) : (
                    <p key={j} className="text-xs text-muted-foreground">
                      <strong>{c.id}</strong> {c.type === "policy" ? c.lines?.[0] : c.title}
                    </p>
                  ),
                )}
              </div>
            ))}
            {busy ? <p className="text-muted-foreground">Looking it up…</p> : null}
            {error ? <ErrorNotice message={error} /> : null}
          </div>
          <form
            className="space-y-2 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (question.trim()) ask(question.trim());
            }}
          >
            <textarea className={FIELD} rows={2} maxLength={1000} aria-label="Your question" value={question} onChange={(e) => setQuestion(e.target.value)} />
            <Button type="submit" disabled={busy || !datasetId || !question.trim()}>Ask</Button>
          </form>
        </SheetContent>
      </Sheet>
    </>
  );
}
