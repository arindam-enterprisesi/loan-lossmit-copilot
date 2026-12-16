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
import { ChatHistory } from "./chat-history";
import { FIELD, Section, useLoad } from "./parts";
import { casePath } from "./pb-nav";

const EXAMPLES = [
  "How many cases are waiting on us, by copilot?",
  "Which personal loan files have exceptions to review?",
  "Summarise PL-0001.",
  "What is the maximum debt service ratio for a personal loan?",
  "How does loss mitigation work?",
];

type Passage = Exclude<ChatMessage["citations"][number], { type: "case" }>;

/** A policy rule or a process guide section. It opens to show its own text. */
function PassageChip({ passage, label }: { passage: Passage; label: string }) {
  return (
    <details className="rounded-md border bg-card px-2 py-0.5 text-xs">
      <summary className="cursor-pointer font-semibold text-teal">{label}</summary>
      {passage.lines.map((line) => (
        <p key={line} className="mt-1">{line}</p>
      ))}
      <p className="mt-1 text-muted-foreground">{passage.source}</p>
    </details>
  );
}

/** A bracketed list of process guide section IDs, as the answer writes it after a sentence. */
const GUIDE_REF = /[ \t]*\[(GUIDE-[A-Z-]+(?:,[ \t]*GUIDE-[A-Z-]+)*)\]/g;

/** The words of an answer. The section IDs leave the sentences, and each paragraph ends with one chip per section it rests on. */
function AnswerText({ content, citations }: { content: string; citations: ChatMessage["citations"] }) {
  const sections = new Map(citations.flatMap((c) => (c.type === "guide" ? [[c.id, c] as const] : [])));
  return (
    <div className="mt-1 space-y-3">
      {content.split(/\n{2,}/).map((paragraph, i) => {
        const used = new Set<Passage>();
        const words = paragraph.replace(GUIDE_REF, (written, list: string) => {
          const found = list.split(",").map((id) => sections.get(id.trim()));
          // A code with no section behind it stays as written, rather than vanish.
          if (!found.every((s) => s !== undefined)) return written;
          found.forEach((s) => used.add(s));
          return "";
        });
        return (
          <div key={i}>
            <p className="whitespace-pre-wrap">{words}</p>
            {used.size ? (
              <div className="mt-1 flex flex-wrap items-start gap-2">
                {[...used].map((s) => (
                  <PassageChip key={s.id} passage={s} label={s.title} />
                ))}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

/** The cases and policy rules an answer rests on, listed under it. Guide sections sit with their paragraphs. */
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
          <PassageChip key={c.id} passage={c} label={c.id} />
        ),
      )}
    </div>
  );
}

/** Read-only questions across every case, the loan policy and how the processes work. Code looks things up; the model words the answer. */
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

  const startNew = () => {
    setConversation(null);
    setMessages([]);
  };

  /** A change to the list: made on the server, then the list is read again. */
  const change = async (work: () => Promise<unknown>) => {
    try {
      await work();
      setError(null);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work.");
    }
  };

  const pin = (id: string, pinned: boolean) => change(() => chatApi.pin(id, pinned));

  const remove = (id: string) =>
    change(async () => {
      await chatApi.remove(id);
      if (id === conversation) startNew();
    });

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
        description="Ask about any case, the whole book, the personal loan policy or how our processes work. It can only read. Check a figure on the case before relying on it."
        actions={
          <Button variant="outline" size="sm" onClick={startNew}>
            New conversation
          </Button>
        }
      />
      <div className="grid gap-4 lg:grid-cols-[14rem_1fr]">
        <ChatHistory items={data?.items ?? []} current={conversation} busy={busy} onOpen={open} onPin={pin} onDelete={remove} />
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
                <AnswerText content={m.content} citations={m.citations} />
                {m.surfaces?.length ? <A2uiMessages messages={m.surfaces} onAction={onAction} /> : null}
                {/* A policy card already shows each rule with its text, so the rule chips would repeat it. */}
                <Citations items={m.citations.filter((c) => c.type !== "guide" && !(c.type === "policy" && surfaceKinds(m.surfaces).includes("policy")))} />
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
