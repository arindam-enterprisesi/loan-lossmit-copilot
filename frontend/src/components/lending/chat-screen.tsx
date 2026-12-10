"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { A2uiMessages } from "@/components/a2ui/surface";
import { PageHeader } from "@/components/layout/page-header";
import { ErrorNotice } from "@/components/shared/error-notice";
import { Button } from "@/components/ui/button";
import { FOLLOW_UP, surfaceKinds, type A2uiAction } from "@/lib/a2ui";
import { chatApi, type ChatMessage } from "@/lib/lending";
import { cn } from "@/lib/utils";
import { FIELD, Section, useLoad } from "./parts";
import { casePath } from "./pb-nav";

const EXAMPLES = [
  "How many cases are waiting on us, by copilot?",
  "Which personal loan files have exceptions to review?",
  "Summarise PL-0001.",
  "What is the maximum debt service ratio for a personal loan?",
];

/** The cases and policy rules an answer rests on. A rule opens to show its own text. */
function Citations({ items }: { items: ChatMessage["citations"] }) {
  if (!items.length) return null;
  return (
    <div className="mt-2 flex flex-wrap items-start gap-2 text-xs">
      {items.map((c) =>
        c.type === "case" ? (
          <Link key={c.id} href={casePath(c.id, c.case_ref)} className="font-semibold text-teal underline">
            {c.case_ref}
          </Link>
        ) : (
          <details key={c.id} className="rounded-md border px-2 py-0.5">
            <summary className="cursor-pointer font-semibold text-teal">{c.id}</summary>
            {c.lines.map((line) => (
              <p key={line} className="mt-1">{line}</p>
            ))}
            <p className="mt-1 text-muted-foreground">{c.source}</p>
          </details>
        ),
      )}
    </div>
  );
}

/** Read-only questions across every case and the loan policy. Code looks things up; the model only words the answer. */
export function ChatScreen() {
  const load = useCallback(() => chatApi.conversations(), []);
  const { data, reload } = useLoad(load);
  const [conversation, setConversation] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const open = async (id: string) => {
    try {
      setMessages((await chatApi.conversation(id)).messages);
      setConversation(id);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not open the conversation.");
    }
  };

  const ask = async (text: string) => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(null);
    setQuestion("");
    setMessages((m) => [...m, { role: "user", content: text, citations: [], at: new Date().toISOString() }]);
    try {
      const reply = await chatApi.ask(text, conversation);
      setConversation(reply.conversation_id);
      setMessages((m) => [...m, reply.answer]);
      if (!conversation) reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
      setQuestion(text);
    } finally {
      setBusy(false);
    }
  };

  /** A button on a card asks the Assistant a question, as if the person had typed it. Nothing else a card sends is acted on. */
  const onAction = (action: A2uiAction) => {
    if (action.name === FOLLOW_UP && action.userMessage) void ask(action.userMessage);
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Assistant"
        description="Ask about any case, the whole book or the personal loan policy. It can only read. Check a figure on the case before relying on it."
        actions={
          <Button variant="outline" size="sm" onClick={() => (setConversation(null), setMessages([]))}>
            New conversation
          </Button>
        }
      />
      <div className="grid gap-4 lg:grid-cols-[14rem_1fr]">
        <Section title="Earlier">
          <ul className="space-y-1">
            {data?.items.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  onClick={() => open(c.id)}
                  className={cn("w-full truncate rounded px-2 py-1 text-left text-sm hover:bg-accent", c.id === conversation && "bg-accent font-semibold")}
                >
                  {c.title}
                </button>
              </li>
            ))}
          </ul>
        </Section>
        <Section title="Conversation">
          {error ? <ErrorNotice message={error} /> : null}
          {messages.length === 0 ? (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-2">
                {EXAMPLES.map((e) => (
                  <Button key={e} size="sm" variant="outline" onClick={() => ask(e)}>
                    {e}
                  </Button>
                ))}
              </div>
              <Link href="/assistant/cards" className="inline-block text-xs font-semibold text-teal underline">
                See sample answer cards (no model needed)
              </Link>
            </div>
          ) : null}
          <ul aria-live="polite" className="space-y-3">
            {messages.map((m, i) => (
              <li key={i} className={cn("rounded-lg border p-3 text-sm", m.role === "user" && "bg-accent")}>
                <div className="text-xs font-semibold text-muted-foreground">{m.role === "user" ? "You" : "Assistant"}</div>
                <p className="mt-1 whitespace-pre-wrap">{m.content}</p>
                {m.surfaces?.length ? <A2uiMessages messages={m.surfaces} onAction={onAction} /> : null}
                {/* A policy card already shows each rule with its text, so the rule chips would repeat it. */}
                <Citations items={surfaceKinds(m.surfaces).includes("policy") ? m.citations.filter((c) => c.type === "case") : m.citations} />
              </li>
            ))}
          </ul>
          {busy ? <p className="text-sm text-muted-foreground">Looking it up…</p> : null}
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              ask(question);
            }}
          >
            <input aria-label="Your question" className={FIELD} maxLength={1000} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask a question" />
            <Button type="submit" disabled={busy || !question.trim()}>
              Ask
            </Button>
          </form>
        </Section>
      </div>
    </div>
  );
}
