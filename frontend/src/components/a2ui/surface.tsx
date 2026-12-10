"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Pill } from "@/components/lending/parts";
import { casePath } from "@/components/lending/pb-nav";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  asBadges,
  asFilterForm,
  asGraph,
  asPoints,
  asSteps,
  asTiles,
  filterQuestion,
  FOLLOW_UP,
  MAX_QUESTION,
  processMessages,
  resolve,
  type A2uiAction,
  type A2uiComponent,
  type FilterFormSpec,
  type Surface,
} from "@/lib/a2ui";
import { cn } from "@/lib/utils";
import { BarChartView, DonutChartView, FlowchartView } from "./lazy";

/** How deep a card may nest. A card from the server is checked for loops, but the screen does not rely on that. */
const MAX_DEPTH = 12;

interface Ctx {
  surface: Surface;
  emit: (sourceComponentId: string, event: unknown) => void;
}
interface NodeProps {
  id: string;
  ctx: Ctx;
  depth: number;
}

// --- reading a property --------------------------------------------------------------------------

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const text = (v: unknown): string => (typeof v === "string" ? v : typeof v === "number" ? String(v) : "");
const prop = (c: A2uiComponent, key: string, ctx: Ctx): unknown => resolve(c[key], ctx.surface.dataModel);
const ids = (c: A2uiComponent): string[] =>
  Array.isArray(c.children) ? c.children.filter((k): k is string => typeof k === "string") : typeof c.child === "string" ? [c.child] : [];
const px = (v: unknown, fallback: number): number => (typeof v === "number" && v >= 0 && v <= 48 ? v : fallback);
const TONES = ["plain", "good", "watch", "bad"];
const tone = (v: unknown): string => (typeof v === "string" && TONES.includes(v) ? v : "plain");

const DOT_TONE: Record<string, string> = {
  plain: "bg-muted-foreground/50",
  good: "bg-success",
  watch: "bg-gold",
  bad: "bg-danger",
};

const CARD_TONE: Record<string, string> = {
  plain: "",
  good: "border-success/40",
  watch: "border-gold/60",
  bad: "border-danger/40",
};

function Children({ c, ctx, depth }: { c: A2uiComponent; ctx: Ctx; depth: number }) {
  return (
    <>
      {ids(c).map((id) => (
        <Node key={id} id={id} ctx={ctx} depth={depth + 1} />
      ))}
    </>
  );
}

/** The text of a Text component, for a button's label. */
function labelOf(id: string | undefined, ctx: Ctx): string {
  const child = id ? ctx.surface.components[id] : undefined;
  return child ? text(prop(child, "text", ctx)) : "";
}

// --- the components -----------------------------------------------------------------------------

type Render = (props: { c: A2uiComponent; ctx: Ctx; depth: number }) => React.ReactNode;

const REGISTRY: Record<string, Render> = {
  Column: ({ c, ctx, depth }) => (
    <div className="flex flex-col" style={{ gap: px(c.gap, 12) }}>
      <Children c={c} ctx={ctx} depth={depth} />
    </div>
  ),
  Row: ({ c, ctx, depth }) => (
    <div className={cn("flex items-stretch", c.wrap === true && "flex-wrap")} style={{ gap: px(c.gap, 8) }}>
      <Children c={c} ctx={ctx} depth={depth} />
    </div>
  ),
  Card: ({ c, ctx, depth }) => (
    <div className={cn("rounded-xl border bg-card p-4", CARD_TONE[tone(c.tone)])}>
      <Children c={c} ctx={ctx} depth={depth} />
    </div>
  ),
  Heading: ({ c, ctx }) => {
    const eyebrow = text(prop(c, "eyebrow", ctx));
    const subtitle = text(prop(c, "subtitle", ctx));
    return (
      <div>
        {eyebrow ? <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{eyebrow}</div> : null}
        <h3 className="font-heading text-lg font-bold text-navy">{text(prop(c, "text", ctx))}</h3>
        {subtitle ? <p className="text-xs text-muted-foreground">{subtitle}</p> : null}
      </div>
    );
  },
  Text: ({ c, ctx }) => (
    <p className={cn("text-sm", c.tone === "muted" && "text-xs text-muted-foreground")}>{text(prop(c, "text", ctx))}</p>
  ),
  Stat: ({ c, ctx }) => {
    const hint = text(prop(c, "hint", ctx));
    return (
      <div className="min-w-[9rem] rounded-lg border bg-panel px-4 py-3">
        <div className="font-heading text-2xl font-bold text-teal">{text(prop(c, "value", ctx))}</div>
        <div className="mt-0.5 text-sm font-semibold text-navy">{text(prop(c, "label", ctx))}</div>
        {hint ? <div className="mt-0.5 text-xs text-muted-foreground">{hint}</div> : null}
      </div>
    );
  },
  Badge: ({ c, ctx }) => <Pill tone={tone(c.tone)}>{text(prop(c, "text", ctx))}</Pill>,
  Divider: () => <hr className="border-border" />,
  Facts: ({ c, ctx }) => {
    const items = prop(c, "items", ctx);
    if (!Array.isArray(items)) return null;
    return (
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        {items.filter(isObject).map((item, i) => (
          <div key={i} className="contents">
            <dt className="text-muted-foreground">{text(item.label)}</dt>
            <dd className="font-medium text-navy">{text(item.value)}</dd>
          </div>
        ))}
      </dl>
    );
  },
  Stats: ({ c, ctx }) => {
    const tiles = asTiles(prop(c, "items", ctx));
    if (!tiles) return null;
    return (
      <div className="flex flex-wrap gap-3">
        {tiles.map((tile, i) => (
          <div key={i} className="min-w-[9rem] rounded-lg border bg-panel px-4 py-3">
            <div className="font-heading text-2xl font-bold text-teal">{text(tile.value)}</div>
            <div className="mt-0.5 text-sm font-semibold text-navy">{tile.label}</div>
            {tile.hint ? <div className="mt-0.5 text-xs text-muted-foreground">{tile.hint}</div> : null}
          </div>
        ))}
      </div>
    );
  },
  Badges: ({ c, ctx }) => {
    const badges = asBadges(prop(c, "items", ctx));
    if (!badges) return null;
    return (
      <div className="flex flex-wrap gap-2">
        {badges.map((badge, i) => (
          <Pill key={i} tone={tone(badge.tone)}>
            {badge.text}
          </Pill>
        ))}
      </div>
    );
  },
  BarChart: ({ c, ctx }) => {
    const points = asPoints(prop(c, "data", ctx));
    if (!points || points.length === 0) return null;
    return <BarChartView points={points} orientation={c.orientation === "vertical" ? "vertical" : "horizontal"} title={text(prop(c, "title", ctx))} />;
  },
  DonutChart: ({ c, ctx }) => {
    const points = asPoints(prop(c, "data", ctx));
    if (!points || points.length === 0) return null;
    return <DonutChartView points={points} title={text(prop(c, "title", ctx))} />;
  },
  Timeline: ({ c, ctx }) => {
    const steps = asSteps(prop(c, "items", ctx));
    const caption = text(prop(c, "caption", ctx));
    if (!steps || steps.length === 0) return null;
    return (
      <div className="space-y-1">
        {caption ? <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{caption}</div> : null}
        <ol className="relative ml-1.5 space-y-3 border-l pl-5">
          {steps.map((step, i) => (
            <li key={i} className="relative">
              <span className={cn("absolute -left-[26px] top-1.5 size-2.5 rounded-full ring-4 ring-card", DOT_TONE[tone(step.tone)])} />
              <div className="text-xs text-muted-foreground">{step.when}</div>
              <div className="text-sm font-semibold text-navy">{step.title}</div>
              {step.detail ? <div className="text-xs text-muted-foreground">{step.detail}</div> : null}
            </li>
          ))}
        </ol>
      </div>
    );
  },
  Flowchart: ({ c, ctx }) => {
    const graph = asGraph(prop(c, "data", ctx));
    if (!graph) return null;
    return <FlowchartView graph={graph} caption={text(prop(c, "caption", ctx))} />;
  },
  FilterForm: ({ c, ctx }) => <FilterFormView form={asFilterForm(prop(c, "form", ctx))} onAsk={(userMessage) => ctx.emit(c.id, { name: FOLLOW_UP, userMessage })} />,
  Details: ({ c, ctx, depth }) => (
    <details open={c.open === true ? true : undefined} className="rounded-lg border px-3 py-2">
      <summary className="cursor-pointer text-sm font-semibold text-navy">{text(prop(c, "summary", ctx))}</summary>
      <div className="mt-2 space-y-2">
        <Children c={c} ctx={ctx} depth={depth} />
      </div>
    </details>
  ),
  CaseLink: ({ c, ctx }) => {
    const ref = text(prop(c, "caseRef", ctx));
    const id = text(prop(c, "caseId", ctx));
    const label = text(prop(c, "label", ctx)) || ref;
    return id ? (
      <Link href={casePath(id, ref)} className="self-center text-sm font-semibold text-teal underline">
        {label}
      </Link>
    ) : (
      <span className="self-center text-sm font-semibold text-navy">{ref}</span>
    );
  },
  Button: ({ c, ctx }) => {
    const action = isObject(c.action) ? c.action : {};
    return (
      <Button type="button" size="sm" variant="outline" onClick={() => ctx.emit(c.id, action.event)}>
        {labelOf(typeof c.child === "string" ? c.child : undefined, ctx)}
      </Button>
    );
  },
  Table: ({ c, ctx }) => {
    const rows = prop(c, "rows", ctx);
    const columns = Array.isArray(c.columns) ? c.columns.filter(isObject) : [];
    if (!Array.isArray(rows)) return null;
    return (
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              {columns.map((col) => (
                <TableHead key={text(col.key)}>{text(col.label)}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.filter(isObject).map((row, r) => (
              <TableRow key={r}>
                {columns.map((col) => (
                  <TableCell key={text(col.key)} className="whitespace-normal align-top">
                    <Cell kind={text(col.kind) || "text"} value={row[text(col.key)]} onAction={(event) => ctx.emit(c.id, event)} />
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    );
  },
};

/** Choices that become a question for the Assistant. Nothing is filtered here: the Assistant looks again. */
function FilterFormView({ form, onAsk }: { form: FilterFormSpec | null; onAsk: (question: string) => void }) {
  const [chosen, setChosen] = useState<Record<string, string>>({});
  if (!form) return null;
  return (
    <form
      className="flex flex-wrap items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onAsk(filterQuestion(form, chosen));
      }}
    >
      {form.fields.map((field) => (
        <label key={field.name} className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
          {field.label}
          <select
            className="h-8 min-w-[10rem] rounded-lg border bg-background px-2 text-sm text-foreground"
            value={chosen[field.name] ?? ""}
            onChange={(event) => setChosen({ ...chosen, [field.name]: event.target.value })}
          >
            <option value="">Any</option>
            {field.options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      ))}
      <Button type="submit" size="sm">
        {form.submit}
      </Button>
    </form>
  );
}

/** One cell of a table. What it holds depends on its column's kind. */
function Cell({ kind, value, onAction }: { kind: string; value: unknown; onAction: (event: unknown) => void }) {
  if (value == null || value === "") return <span className="text-muted-foreground">—</span>;
  if (kind === "badge" && isObject(value)) return <Pill tone={tone(value.tone)}>{text(value.text)}</Pill>;
  if (kind === "case" && isObject(value)) {
    const ref = text(value.caseRef);
    const id = text(value.caseId);
    return id ? (
      <Link href={casePath(id, ref)} className="font-semibold text-teal underline">
        {ref}
      </Link>
    ) : (
      <span className="font-semibold">{ref}</span>
    );
  }
  if (kind === "action" && isObject(value)) {
    return (
      <Button type="button" size="xs" variant="outline" onClick={() => onAction(value.event)}>
        {text(value.label)}
      </Button>
    );
  }
  return <>{text(value)}</>;
}

function Node({ id, ctx, depth }: NodeProps) {
  const component = ctx.surface.components[id];
  const render = component ? REGISTRY[component.component] : undefined;
  if (!component || !render || depth > MAX_DEPTH) return null;
  return <>{render({ c: component, ctx, depth })}</>;
}

// --- a card, and the cards of an answer ----------------------------------------------------------

/** A question for the Assistant, if the event is one. Anything else a card might ask for is dropped. */
function questionOf(event: unknown, model: unknown): { userMessage: string; context: Record<string, unknown> } | null {
  if (!isObject(event) || event.name !== FOLLOW_UP || typeof event.userMessage !== "string") return null;
  const userMessage = event.userMessage.trim();
  if (!userMessage || userMessage.length > MAX_QUESTION) return null;
  const context = isObject(event.context) ? Object.fromEntries(Object.entries(event.context).map(([k, v]) => [k, resolve(v, model)])) : {};
  return { userMessage, context };
}

export function A2uiSurface({ surface, onAction }: { surface: Surface; onAction?: (action: A2uiAction) => void }) {
  const ctx: Ctx = {
    surface,
    emit: (sourceComponentId, event) => {
      const question = questionOf(event, surface.dataModel);
      if (!question || !onAction) return;
      onAction({
        name: FOLLOW_UP,
        surfaceId: surface.id,
        sourceComponentId,
        timestamp: new Date().toISOString(),
        userMessage: question.userMessage,
        context: question.context,
      });
    },
  };
  return (
    <section aria-label="Answer card" data-testid="a2ui-surface" data-kind={surface.kind ?? ""}>
      <Node id="root" ctx={ctx} depth={0} />
    </section>
  );
}

/** The cards that came with an answer. A message that fails the checks is left out; the answer's words remain. */
export function A2uiMessages({ messages, onAction }: { messages: readonly unknown[]; onAction?: (action: A2uiAction) => void }) {
  const { surfaces } = useMemo(() => processMessages(messages), [messages]);
  if (surfaces.length === 0) return null;
  return (
    <div className="mt-3 space-y-3">
      {surfaces.map((surface) => (
        <A2uiSurface key={surface.id} surface={surface} onAction={onAction} />
      ))}
    </div>
  );
}
