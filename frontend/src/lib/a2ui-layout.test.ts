import { describe, expect, it } from "vitest";
import { layoutGraph, NODE_H, NODE_W } from "./a2ui-layout";

const ids = (...names: string[]) => names.map((id) => ({ id }));

describe("layoutGraph", () => {
  it("puts a stage one column after the furthest stage that leads to it", () => {
    const { positions } = layoutGraph(ids("a", "b", "c", "d"), [
      { from: "a", to: "b" },
      { from: "b", to: "c" },
      { from: "a", to: "c" }, // a shortcut does not pull c back
      { from: "a", to: "d" },
    ]);
    const column = (id: string) => positions[id].x / (NODE_W + 56);
    expect([column("a"), column("b"), column("c"), column("d")]).toEqual([0, 1, 2, 1]);
  });

  it("stacks stages in a column in the order they came and centres a short column", () => {
    const { positions, height, width } = layoutGraph(ids("a", "b", "c", "d"), [
      { from: "a", to: "b" },
      { from: "a", to: "c" },
      { from: "b", to: "d" },
      { from: "c", to: "d" },
    ]);
    expect(positions.b.y).toBeLessThan(positions.c.y);
    expect(positions.a.y).toBe(positions.d.y); // the lone stages sit between the two above and below
    expect(positions.a.y).toBe((positions.b.y + positions.c.y) / 2);
    expect(height).toBe(2 * NODE_H + 24);
    expect(width).toBe(3 * NODE_W + 2 * 56);
  });

  it("copes with stages that nothing joins, arrows to nowhere, and a loop", () => {
    const alone = layoutGraph(ids("a", "b"), [{ from: "a", to: "ghost" }]);
    expect(Object.keys(alone.positions)).toEqual(["a", "b"]);
    const loop = layoutGraph(ids("a", "b"), [
      { from: "a", to: "b" },
      { from: "b", to: "a" },
    ]);
    expect(Object.keys(loop.positions).sort()).toEqual(["a", "b"]); // it ends, which is all a loop may ask
    expect(layoutGraph([], []).width).toBeLessThanOrEqual(0);
  });
});
