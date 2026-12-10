"use client";

import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, Cell, LabelList, Pie, PieChart, Tooltip, XAxis, YAxis } from "recharts";
import type { Point } from "@/lib/a2ui";

// Colours for what a bar or a slice stands for. A group with no tone (a copilot, a status) is only a
// category, so it takes the next colour of the palette; a tone is the one thing that carries a meaning.
const PALETTE = [
  "var(--teal)",
  "var(--navy)",
  "color-mix(in srgb, var(--teal) 55%, white)",
  "color-mix(in srgb, var(--navy) 55%, white)",
  "var(--muted-foreground)",
  "color-mix(in srgb, var(--teal) 30%, white)",
];
const TONE_FILL: Record<string, string> = { good: "var(--success)", watch: "var(--gold)", bad: "var(--danger)" };
const colourOf = (point: Point, index: number): string => (point.tone ? TONE_FILL[point.tone] : undefined) ?? PALETTE[index % PALETTE.length];

/** The width of an element, so a chart can be drawn at it. Falls back to a fixed width where nothing can be measured. */
function useWidth(fallback: number): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const measured = Math.round(element.getBoundingClientRect().width);
      if (measured > 0) setWidth(measured);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

const summary = (title: string, points: Point[]): string => `${title}: ${points.map((p) => `${p.label} ${p.value}`).join(", ")}`;

/** The same figures as text, for anyone who cannot see the picture. */
function AsText({ points }: { points: Point[] }) {
  return (
    <ul className="sr-only">
      {points.map((p, i) => (
        <li key={i}>
          {p.label}: {p.value}
        </li>
      ))}
    </ul>
  );
}

export function BarChartView({ points, orientation, title }: { points: Point[]; orientation: "horizontal" | "vertical"; title: string }) {
  const [ref, width] = useWidth(480);
  const horizontal = orientation === "horizontal";
  const labelWidth = Math.min(190, Math.max(60, Math.max(...points.map((p) => p.label.length)) * 6.6 + 12));
  const height = horizontal ? points.length * 34 + 36 : 240;
  return (
    <figure className="space-y-1">
      {title ? <figcaption className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</figcaption> : null}
      <div ref={ref} role="img" aria-label={summary(title || "Chart", points)} className="w-full overflow-hidden">
        <BarChart
          width={width}
          height={height}
          data={points}
          layout={horizontal ? "vertical" : "horizontal"}
          margin={{ top: 8, right: 32, bottom: 4, left: 4 }}
          accessibilityLayer={false}
        >
          {horizontal ? (
            <>
              <XAxis type="number" hide />
              <YAxis type="category" dataKey="label" width={labelWidth} tickLine={false} axisLine={false} tick={{ fontSize: 12 }} interval={0} />
            </>
          ) : (
            <>
              <XAxis type="category" dataKey="label" tickLine={false} axisLine={false} tick={{ fontSize: 11 }} interval={0} />
              <YAxis type="number" hide />
            </>
          )}
          <Tooltip cursor={{ fill: "var(--panel)" }} />
          <Bar dataKey="value" radius={4} isAnimationActive={false} maxBarSize={28}>
            {points.map((p, i) => (
              <Cell key={i} fill={colourOf(p, i)} />
            ))}
            <LabelList dataKey="value" position={horizontal ? "right" : "top"} style={{ fontSize: 12, fontWeight: 600 }} />
          </Bar>
        </BarChart>
      </div>
      <AsText points={points} />
    </figure>
  );
}

export function DonutChartView({ points, title }: { points: Point[]; title: string }) {
  return (
    <figure className="space-y-1">
      {title ? <figcaption className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</figcaption> : null}
      <div className="flex flex-wrap items-center gap-6">
        <div role="img" aria-label={summary(title || "Chart", points)}>
          <PieChart width={200} height={200} accessibilityLayer={false}>
            <Pie data={points} dataKey="value" nameKey="label" innerRadius={55} outerRadius={88} paddingAngle={points.length > 1 ? 2 : 0} isAnimationActive={false} stroke="none">
              {points.map((p, i) => (
                <Cell key={i} fill={colourOf(p, i)} />
              ))}
            </Pie>
            <Tooltip />
          </PieChart>
        </div>
        <ul className="space-y-1.5 text-sm" aria-hidden>
          {points.map((p, i) => (
            <li key={i} className="flex items-center gap-2">
              <span className="size-3 shrink-0 rounded-sm" style={{ background: colourOf(p, i) }} />
              <span className="text-navy">{p.label}</span>
              <span className="ml-1 font-semibold tabular-nums text-teal">{p.value}</span>
            </li>
          ))}
        </ul>
      </div>
      <AsText points={points} />
    </figure>
  );
}
