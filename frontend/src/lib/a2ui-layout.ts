// Where the boxes of a flowchart go. The server sends stages and arrows, not positions: left to right,
// a stage sits one column after the furthest stage that leads to it, and stages in a column are stacked
// in the order they came.

export const NODE_W = 184;
export const NODE_H = 68;
const COLUMN_GAP = 56;
const ROW_GAP = 24;

export interface Layout {
  positions: Record<string, { x: number; y: number }>;
  width: number;
  height: number;
}

export function layoutGraph(nodes: readonly { id: string }[], edges: readonly { from: string; to: string }[]): Layout {
  const column: Record<string, number> = Object.fromEntries(nodes.map((n) => [n.id, 0]));
  // Longest path from a stage nothing leads to. A loop in the arrows cannot make this run on: it stops after one pass per stage.
  for (let pass = 0; pass < nodes.length; pass++) {
    let moved = false;
    for (const { from, to } of edges) {
      if (column[from] !== undefined && column[to] !== undefined && column[to] < column[from] + 1 && column[from] + 1 < nodes.length) {
        column[to] = column[from] + 1;
        moved = true;
      }
    }
    if (!moved) break;
  }
  const columns: string[][] = [];
  for (const n of nodes) (columns[column[n.id]] ??= []).push(n.id);
  const tallest = Math.max(1, ...columns.map((ids) => ids?.length ?? 0));
  const positions: Layout["positions"] = {};
  columns.forEach((ids, x) => {
    (ids ?? []).forEach((id, row) => {
      positions[id] = {
        x: x * (NODE_W + COLUMN_GAP),
        y: ((tallest - ids.length) / 2 + row) * (NODE_H + ROW_GAP),
      };
    });
  });
  return {
    positions,
    width: columns.length * (NODE_W + COLUMN_GAP) - COLUMN_GAP,
    height: tallest * (NODE_H + ROW_GAP) - ROW_GAP,
  };
}
