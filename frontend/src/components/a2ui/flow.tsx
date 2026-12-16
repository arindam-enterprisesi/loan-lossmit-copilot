"use client";

import "@xyflow/react/dist/style.css";
import { Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { useMemo } from "react";
import type { Graph } from "@/lib/a2ui";
import { layoutGraph, NODE_H, NODE_W } from "@/lib/a2ui-layout";
import { cn } from "@/lib/utils";

const TONE_BOX: Record<string, string> = {
  plain: "border-border bg-card",
  good: "border-success/60 bg-success/10",
  watch: "border-gold/70 bg-gold/10",
  bad: "border-danger/60 bg-danger/10",
};
const TONE_DOT: Record<string, string> = {
  plain: "bg-muted-foreground/50",
  good: "bg-success",
  watch: "bg-gold",
  bad: "bg-danger",
};

type StageData = { label: string; note: string; tone: string };

function StageNode({ data }: NodeProps<Node<StageData>>) {
  return (
    <div className={cn("flex h-full flex-col justify-center rounded-lg border px-3 py-1.5 text-left shadow-sm", TONE_BOX[data.tone] ?? TONE_BOX.plain)}>
      <Handle type="target" position={Position.Left} className="!size-1.5 !border-0 !bg-muted-foreground/50" isConnectable={false} />
      <div className="flex items-center gap-1.5 text-sm font-semibold text-navy">
        <span className={cn("size-2 shrink-0 rounded-full", TONE_DOT[data.tone] ?? TONE_DOT.plain)} />
        <span className="truncate">{data.label}</span>
      </div>
      {data.note ? <div className="line-clamp-2 text-[11px] leading-tight text-muted-foreground">{data.note}</div> : null}
      <Handle type="source" position={Position.Right} className="!size-1.5 !border-0 !bg-muted-foreground/50" isConnectable={false} />
    </div>
  );
}

const nodeTypes = { stage: StageNode };

/** Stages and the arrows between them, drawn left to right. It is a picture of what the server sent: nothing on it can be moved or changed. */
export function FlowchartView({ graph, caption }: { graph: Graph; caption?: string }) {
  const { nodes, edges, height } = useMemo(() => {
    const layout = layoutGraph(graph.nodes, graph.edges);
    const nodes: Node<StageData>[] = graph.nodes.map((n) => ({
      id: n.id,
      type: "stage",
      position: layout.positions[n.id] ?? { x: 0, y: 0 },
      data: { label: n.label, note: n.note ?? "", tone: n.tone ?? "plain" },
      width: NODE_W,
      height: NODE_H,
      draggable: false,
      selectable: false,
      connectable: false,
    }));
    const edges: Edge[] = graph.edges.map((e, i) => ({
      id: `e${i}`,
      source: e.from,
      target: e.to,
      type: "smoothstep",
      markerEnd: { type: MarkerType.ArrowClosed },
      selectable: false,
    }));
    return { nodes, edges, height: Math.max(180, layout.height + 48) };
  }, [graph]);
  return (
    <figure className="space-y-1">
      {caption ? <figcaption className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{caption}</figcaption> : null}
      <div className="w-full overflow-hidden rounded-lg border bg-panel" style={{ height }}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={{ padding: 0.12, maxZoom: 1 }}
          minZoom={0.3}
          maxZoom={1}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          zoomOnScroll={false}
          zoomOnDoubleClick={false}
          panOnDrag={false}
          preventScrolling={false}
        />
      </div>
      <ol className="sr-only">
        {graph.nodes.map((n) => (
          <li key={n.id}>
            {n.label}
            {n.note ? `: ${n.note}` : ""}
          </li>
        ))}
      </ol>
    </figure>
  );
}
