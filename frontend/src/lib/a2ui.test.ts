import { describe, expect, it } from "vitest";
import { SAMPLES } from "@/components/a2ui/samples";
import {
  applyMessage,
  asFilterForm,
  asGraph,
  CATALOG_ID,
  filterQuestion,
  getPath,
  processMessages,
  resolve,
  setPath,
  surfaceKinds,
  validateMessage,
  type A2uiMessage,
  type Surface,
} from "./a2ui";

function card(change?: (surface: Record<string, unknown> & { components: Record<string, unknown>[] }) => void): A2uiMessage {
  const surface = {
    surfaceId: "s1",
    catalogId: CATALOG_ID,
    components: [
      { id: "root", component: "Card", child: "body" },
      { id: "body", component: "Column", children: ["title", "go"] },
      { id: "title", component: "Heading", text: { "@path": "/name" } },
      { id: "go_label", component: "Text", text: "Go" },
      { id: "go", component: "Button", child: "go_label", action: { event: { name: "ask_followup", userMessage: "Summarise PL-1." } } },
    ],
    dataModel: { name: "Hello", rows: [{ a: 1 }] },
    metadata: { kind: "list" },
  };
  change?.(surface);
  return { version: "1.0", createSurface: surface } as unknown as A2uiMessage;
}
const problems = (change: Parameters<typeof card>[0]) => validateMessage(card(change));

describe("validateMessage", () => {
  it("accepts a well-formed card", () => {
    expect(validateMessage(card())).toEqual([]);
  });

  it("accepts every sample card the backend built", () => {
    expect(SAMPLES.length).toBeGreaterThan(3);
    for (const sample of SAMPLES) {
      for (const message of sample.messages) expect(validateMessage(message), sample.title).toEqual([]);
    }
  });

  it("insists on the version, one kind of message and the catalog", () => {
    expect(validateMessage({ ...(card() as object), version: "0.9" })).toContain("wrong version");
    expect(validateMessage({ version: "1.0", createSurface: {}, deleteSurface: {} })).toContain("a message must have exactly one kind");
    expect(validateMessage({ version: "1.0", runScript: {} })).toContain("a message kind that is not understood");
    expect(validateMessage("text")).toEqual(["not a message"]);
    expect(problems((s) => (s.catalogId = "other"))).toContain("wrong catalog");
  });

  it("needs exactly one root, and unique identifier IDs", () => {
    expect(problems((s) => s.components.shift())).toContain("no root component");
    expect(problems((s) => s.components.push({ ...s.components[2] }))).toContain("a repeated ID");
    expect(problems((s) => (s.components[2].id = "not-valid"))).toContain("an ID that is not an identifier");
  });

  it("only allows components and properties the catalog has", () => {
    expect(problems((s) => (s.components[2].component = "Script"))).toContain("a component that is not in the catalog");
    expect(problems((s) => (s.components[2].onClick = "x"))).toContain("a property Heading does not have");
    expect(problems((s) => Object.assign(s.components[2], { component: "Badge", tone: "rainbow" }))).toContain("a tone that does not exist");
    expect(problems((s) => Object.assign(s.components[3], { tone: "muted" }))).toEqual([]);
  });

  it("wants children that exist, no loops and nothing left over", () => {
    expect(problems((s) => (s.components[1].children = ["title", "ghost"]))).toContain("a child that does not exist");
    expect(problems((s) => (s.components[1].children = ["title", "go", "body"]))).toContain("a component used twice or a loop");
    expect(problems((s) => s.components.push({ id: "lost", component: "Divider" }))).toContain("a component that cannot be reached from root");
  });

  it("lets a button do one thing: ask a question", () => {
    const bad = "an action that is not a follow-up question";
    expect(problems((s) => (s.components[4].action = { event: { name: "delete_case" } }))).toContain(bad);
    expect(problems((s) => (s.components[4].action = { event: { name: "ask_followup", userMessage: "x".repeat(1001) } }))).toContain(bad);
    expect(problems((s) => (s.components[4].action = {}))).toContain(bad);
  });

  it("checks table columns, rows and the actions inside cells", () => {
    const withTable = (table: Record<string, unknown>) => (s: { components: Record<string, unknown>[] }) => {
      s.components.push({ id: "t", component: "Table", ...table });
      (s.components[1].children as string[]).push("t");
    };
    const column = { key: "a", label: "A", kind: "action" };
    expect(problems(withTable({ columns: [{ key: "a", label: "A" }], rows: { "@path": "/rows" } }))).toEqual([]);
    expect(problems(withTable({ columns: [column], rows: { "@path": "/rows" } }))).toContain("an action that is not a follow-up question"); // a number is not an action
    expect(problems(withTable({ columns: [column], rows: { "@path": "/missing" } }))).toContain("table rows that are not a list of rows");
    expect(problems(withTable({ columns: [{ ...column, kind: "script" }], rows: [] }))).toContain("a table column that is not valid");
    expect(problems(withTable({ columns: [column], rows: [{ a: { label: "x", event: { name: "other" } } }] }))).toContain(
      "an action that is not a follow-up question",
    );
  });

  it("checks the other kinds of message", () => {
    expect(validateMessage({ version: "1.0", updateDataModel: { surfaceId: "s1", path: "/name", value: "x" } })).toEqual([]);
    expect(validateMessage({ version: "1.0", updateDataModel: { surfaceId: "s1", path: "name", value: "x" } })).toContain("a path that is not a JSON Pointer");
    expect(validateMessage({ version: "1.0", updateDataModel: { surfaceId: "s1" } })).toContain("an update without a surface or a value");
    expect(validateMessage({ version: "1.0", deleteSurface: { surfaceId: "s1" } })).toEqual([]);
    expect(validateMessage({ version: "1.0", deleteSurface: {} })).toContain("a delete without a surface");
  });
});

/** The card with one more component in its body and some data for it. */
const withData = (component: Record<string, unknown>, data: Record<string, unknown>) =>
  problems((s) => {
    s.components.push(component);
    (s.components[1].children as string[]).push(component.id as string);
    Object.assign(s.dataModel as Record<string, unknown>, data);
  });

describe("charts, tiles, a timeline, a flowchart and a form", () => {
  const SERIES = [
    { label: "A", value: 3, tone: "plain" },
    { label: "B", value: 1 },
  ];

  it("wants chart data that is labelled numbers, and a direction that exists", () => {
    const bar = { id: "c", component: "BarChart", data: { "@path": "/s" } };
    const sad = "chart data that is not label and number";
    expect(withData(bar, { s: SERIES })).toEqual([]);
    expect(withData({ ...bar, orientation: "vertical" }, { s: SERIES })).toEqual([]);
    expect(withData({ ...bar, orientation: "sideways" }, { s: SERIES })).toContain("a chart direction that does not exist");
    expect(withData(bar, { s: [{ label: "A", value: "3" }] })).toContain(sad);
    expect(withData(bar, { s: [{ label: "A", value: true }] })).toContain(sad);
    expect(withData(bar, {})).toContain(sad); // nothing there to draw
    expect(withData({ ...bar, data: [{ label: "A", value: 1, tone: "pink" }] }, {})).toContain(sad);
    expect(withData({ id: "c", component: "DonutChart", data: { "@path": "/s" }, title: "Shares" }, { s: SERIES })).toEqual([]);
    expect(withData({ id: "c", component: "DonutChart", data: { "@path": "/s" }, orientation: "vertical" }, { s: SERIES })).toContain(
      "a property DonutChart does not have",
    );
  });

  it("checks tiles, badges, facts and timeline steps for their shape", () => {
    const at = (component: string, extra = {}) => ({ id: "c", component, items: { "@path": "/s" }, ...extra });
    expect(withData(at("Stats"), { s: [{ label: "A", value: "1,000.00", hint: "BBD" }] })).toEqual([]);
    expect(withData(at("Stats"), { s: SERIES })).toEqual([]);
    expect(withData(at("Stats"), { s: [{ label: "A" }] })).toContain("tiles that are not label and value");
    expect(withData(at("Badges"), { s: [{ text: "Open", tone: "good" }] })).toEqual([]);
    expect(withData(at("Badges"), { s: [{ text: "Open", tone: "pink" }] })).toContain("badges that are not text and tone");
    expect(withData(at("Facts"), { s: [{ label: "A" }] })).toContain("facts that are not label and value");
    expect(withData(at("Timeline", { caption: "Newest first" }), { s: [{ when: "2026-12-08", title: "Moved" }] })).toEqual([]);
    expect(withData(at("Timeline"), { s: [{ when: "2026-12-08" }] })).toContain("timeline steps that are not date and title");
  });

  it("wants a flowchart's arrows to join its stages", () => {
    const chart = { id: "c", component: "Flowchart", data: { "@path": "/g" } };
    const nodes = [{ id: "a", label: "A", tone: "good", note: "Done" }, { id: "b", label: "B" }];
    const sad = "a flowchart that is not stages and arrows";
    expect(withData(chart, { g: { nodes, edges: [{ from: "a", to: "b" }] } })).toEqual([]);
    expect(withData(chart, { g: { nodes, edges: [{ from: "a", to: "z" }] } })).toContain(sad);
    expect(withData(chart, { g: { nodes: [...nodes, nodes[0]], edges: [] } })).toContain(sad);
    expect(withData(chart, { g: { nodes: [{ id: "a b", label: "A" }], edges: [] } })).toContain(sad);
    expect(withData(chart, { g: { nodes: [], edges: [] } })).toContain(sad);
    expect(withData(chart, { g: { nodes, edges: "a->b" } })).toContain(sad);
    const many = Array.from({ length: 31 }, (_, i) => ({ id: `n${i}`, label: "N" }));
    expect(withData(chart, { g: { nodes: many, edges: [] } })).toContain(sad);
    expect(asGraph({ nodes, edges: [] })?.nodes).toHaveLength(2);
    expect(asGraph("x")).toBeNull();
  });

  it("wants a filter form to be a question's opening words and fields that add a phrase", () => {
    const form = { id: "c", component: "FilterForm", form: { "@path": "/f" } };
    const field = { name: "status", label: "Status", phrase: "with the status {}", options: [{ value: "Open", label: "Open" }] };
    const base = { base: "Show the cases", submit: "Go", fields: [field] };
    const sad = "a filter form that is not valid";
    expect(withData(form, { f: base })).toEqual([]);
    for (const change of [
      { fields: [] },
      { base: 3 },
      { fields: [{ ...field, phrase: "with the status" }] }, // nowhere to put the choice
      { fields: [{ ...field, options: [] }] },
      { fields: [{ ...field, name: "no spaces" }] },
      { fields: [field, field] }, // two fields with one name
      { fields: [{ ...field, options: [{ value: "x", label: "y".repeat(1000) }] }] },
    ]) {
      expect(withData(form, { f: { ...base, ...change } }), JSON.stringify(change)).toContain(sad);
    }
    expect(asFilterForm(base)).toBe(base);
  });

  it("makes a question out of the choices: the opening words, then a phrase for each choice made", () => {
    const form = asFilterForm({
      base: "Show the cases",
      submit: "Go",
      fields: [
        { name: "copilot", label: "Copilot", phrase: "for {}", options: [{ value: "pl", label: "Personal loan" }] },
        { name: "status", label: "Status", phrase: "with the status {}", options: [{ value: "Open", label: "Open" }] },
      ],
    })!;
    expect(filterQuestion(form, {})).toBe("Show the cases.");
    expect(filterQuestion(form, { copilot: "pl" })).toBe("Show the cases for Personal loan.");
    expect(filterQuestion(form, { copilot: "pl", status: "Open" })).toBe("Show the cases for Personal loan with the status Open.");
    expect(filterQuestion(form, { status: "Closed forever" })).toBe("Show the cases."); // a choice that was not offered counts for nothing
    const dollars = asFilterForm({ base: "Show", submit: "Go", fields: [{ name: "s", label: "S", phrase: "{}", options: [{ value: "v", label: "$& $1" }] }] })!;
    expect(filterQuestion(dollars, { s: "v" })).toBe("Show $& $1.");
  });
});

describe("the data model", () => {
  const model = { a: { "b/c": [10, 20] }, "~x": 1 };

  it("reads JSON Pointers, including escaped characters", () => {
    expect(getPath(model, "/a/b~1c/1")).toBe(20);
    expect(getPath(model, "/~0x")).toBe(1);
    expect(getPath(model, "/")).toBe(model);
    expect(getPath(model, "/nowhere/deeper")).toBeUndefined();
  });

  it("writes a copy and leaves the original alone", () => {
    const next = setPath(model, "/a/b~1c/0", 99) as typeof model;
    expect(next.a["b/c"]).toEqual([99, 20]);
    expect(model.a["b/c"]).toEqual([10, 20]);
    expect(setPath({}, "/new/deep", "v")).toEqual({ new: { deep: "v" } });
    expect(setPath({ k: 1, j: 2 }, "/k", null)).toEqual({ j: 2 }); // null removes the key
  });

  it("resolves a binding or passes a literal through", () => {
    expect(resolve({ "@path": "/a/b~1c/0" }, model)).toBe(10);
    expect(resolve("plain", model)).toBe("plain");
    expect(resolve({ "@path": "/nowhere" }, model)).toBeUndefined();
  });
});

describe("processing messages", () => {
  it("makes a card from createSurface and keeps what its metadata says it is about", () => {
    const { surfaces, problems: found } = processMessages([card()]);
    expect(found).toEqual([]);
    expect(surfaces).toHaveLength(1);
    expect(surfaces[0]).toMatchObject({ id: "s1", kind: "list", dataModel: { name: "Hello" } });
    expect(Object.keys(surfaces[0].components)).toContain("root");
    expect(surfaceKinds([card()])).toEqual(["list"]);
    expect(surfaceKinds(undefined)).toEqual([]);
  });

  it("applies a data update to a card, and deleting a card removes it", () => {
    const created = applyMessage({}, card());
    const updated = applyMessage(created, { version: "1.0", updateDataModel: { surfaceId: "s1", path: "/name", value: "Changed" } });
    expect((updated.s1 as Surface).dataModel).toMatchObject({ name: "Changed", rows: [{ a: 1 }] });
    expect((created.s1 as Surface).dataModel).toMatchObject({ name: "Hello" }); // the earlier state is untouched
    const replaced = applyMessage(created, { version: "1.0", updateDataModel: { surfaceId: "s1", value: { name: "Whole" } } });
    expect((replaced.s1 as Surface).dataModel).toEqual({ name: "Whole" });
    expect(applyMessage(updated, { version: "1.0", deleteSurface: { surfaceId: "s1" } })).toEqual({});
  });

  it("ignores an update for a card that does not exist and a second card with the same ID", () => {
    expect(applyMessage({}, { version: "1.0", updateDataModel: { surfaceId: "nope", value: 1 } })).toEqual({});
    const once = applyMessage({}, card());
    expect(applyMessage(once, card((s) => (s.dataModel = { name: "Second" })))).toBe(once);
  });

  it("leaves out a message that fails its checks and reports why", () => {
    const { surfaces, problems: found } = processMessages([card((s) => s.components.shift()), { version: "1.0", boom: {} }, card()]);
    expect(surfaces).toHaveLength(1);
    expect(found).toEqual(["no root component", "a message kind that is not understood"]);
  });
});
