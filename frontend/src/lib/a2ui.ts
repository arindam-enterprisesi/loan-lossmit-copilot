// A2UI (Agent-to-User Interface) in the Assistant: the server describes a card as JSON messages, and this
// app draws it with its own components. Only the pieces below are understood; anything else is ignored.
//
// The messages follow the A2UI v1.0 protocol: `{ version: "1.0", createSurface: { surfaceId, catalogId,
// components, dataModel } }`. Components are a flat list that refer to each other by ID, exactly one is
// `root`, and a value is a literal or a binding into the data model (`{ "@path": "/cases" }`, a JSON
// Pointer). `updateDataModel` and `deleteSurface` are handled too, although the server sends only
// `createSurface` today.
//
// The backend makes the data of every card from its own look-ups, and either a model or a fixed template
// lays the card out, so no figure is worked out here. The frontend's job is to check a message against
// the catalog and draw it. A button on a card, or a filter form, can only ask the Assistant a follow-up
// question, as if the person had typed it.

export const A2UI_VERSION = "1.0";
export const CATALOG_ID = "urn:lending-copilot:a2ui:assistant:v1";
/** The one event a card may send: a question for the Assistant. */
export const FOLLOW_UP = "ask_followup";
export const MAX_QUESTION = 1000;

/** The components a card may use, and the properties each may carry besides `id` and `component`. */
export const CATALOG: Record<string, readonly string[]> = {
  Column: ["children", "gap"],
  Row: ["children", "gap", "wrap"],
  Card: ["child", "tone"],
  Heading: ["text", "eyebrow", "subtitle"],
  Text: ["text", "tone"],
  Stat: ["label", "value", "hint"],
  Badge: ["text", "tone"],
  Divider: [],
  Facts: ["items"],
  Stats: ["items"],
  Badges: ["items"],
  Table: ["columns", "rows", "caption"],
  BarChart: ["title", "data", "orientation"],
  DonutChart: ["title", "data"],
  Timeline: ["items", "caption"],
  Flowchart: ["data", "caption"],
  FilterForm: ["form"],
  Details: ["summary", "child", "open"],
  CaseLink: ["caseId", "caseRef", "label"],
  Button: ["child", "action", "variant"],
};
export const TABLE_KINDS = ["text", "badge", "case", "action"] as const;
export type TableKind = (typeof TABLE_KINDS)[number];
export type Tone = "plain" | "good" | "watch" | "bad";
const TONES: readonly string[] = ["plain", "good", "watch", "bad"];
const TEXT_TONES: readonly string[] = ["plain", "muted"];
const MAX_COMPONENTS = 400;
const MAX_ROWS = 60;
const MAX_NODES = 30;
const MAX_EDGES = 60;
const MAX_FIELDS = 4;
const MAX_OPTIONS = 12;
export const ORIENTATIONS = ["horizontal", "vertical"] as const;
const ID = /^[A-Za-z_][A-Za-z0-9_]*$/;

export interface Binding {
  "@path": string;
}
export type A2uiComponent = { id: string; component: string } & Record<string, unknown>;
export interface CreateSurface {
  surfaceId: string;
  catalogId?: string;
  components?: A2uiComponent[];
  dataModel?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
}
export type A2uiMessage =
  | { version: "1.0"; createSurface: CreateSurface }
  | { version: "1.0"; updateDataModel: { surfaceId: string; path?: string; value: unknown } }
  | { version: "1.0"; deleteSurface: { surfaceId: string } };

/** A card that has been created: its components by ID, and the data they are bound to. */
export interface Surface {
  id: string;
  components: Record<string, A2uiComponent>;
  dataModel: unknown;
  /** What the card is about (`count`, `list`, `case`, `composed` ...), from its metadata. */
  kind: string | null;
}

/** What the card sends back when a button is pressed (the A2UI renderer-to-agent `action`). */
export interface A2uiAction {
  name: string;
  surfaceId: string;
  sourceComponentId: string;
  timestamp: string;
  userMessage?: string;
  context: Record<string, unknown>;
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
export const isBinding = (v: unknown): v is Binding => isObject(v) && typeof v["@path"] === "string";

// --- the data model ------------------------------------------------------------------------------

const parts = (pointer: string): string[] =>
  pointer === "" || pointer === "/" ? [] : pointer.split("/").slice(1).map((p) => p.replace(/~1/g, "/").replace(/~0/g, "~"));

/** The value a JSON Pointer leads to, or `undefined` when it leads nowhere. */
export function getPath(model: unknown, pointer: string): unknown {
  let current: unknown = model;
  for (const part of parts(pointer)) {
    if (Array.isArray(current)) current = current[Number(part)];
    else if (isObject(current)) current = current[part];
    else return undefined;
  }
  return current;
}

/** A copy of `model` with `value` at `pointer`. A null value removes the key. The model itself is not changed. */
export function setPath(model: unknown, pointer: string, value: unknown): unknown {
  const walk = (node: unknown, rest: string[]): unknown => {
    if (rest.length === 0) return value;
    const [head, ...tail] = rest;
    if (Array.isArray(node)) {
      const copy = [...node];
      copy[Number(head)] = walk(copy[Number(head)], tail);
      return copy;
    }
    const copy: Record<string, unknown> = isObject(node) ? { ...node } : {};
    if (tail.length === 0 && value === null) delete copy[head];
    else copy[head] = walk(copy[head], tail);
    return copy;
  };
  return walk(model, parts(pointer));
}

/** A literal as it is, or the value a binding points to. */
export function resolve(value: unknown, model: unknown): unknown {
  return isBinding(value) ? getPath(model, value["@path"]) : value;
}

// --- checking a message --------------------------------------------------------------------------

function checkEvent(event: unknown, found: string[]): void {
  const ok =
    isObject(event) &&
    event.name === FOLLOW_UP &&
    typeof event.userMessage === "string" &&
    event.userMessage.trim().length > 0 &&
    event.userMessage.length <= MAX_QUESTION;
  if (!ok) found.push("an action that is not a follow-up question");
}

function checkTable(component: A2uiComponent, model: unknown, found: string[]): void {
  const columns = component.columns;
  if (!Array.isArray(columns) || columns.length === 0) return void found.push("a table without columns");
  for (const column of columns) {
    const kind = isObject(column) ? (column.kind ?? "text") : null;
    if (!isObject(column) || typeof column.key !== "string" || typeof column.label !== "string" || !TABLE_KINDS.includes(kind as TableKind)) {
      return void found.push("a table column that is not valid");
    }
  }
  const rows = resolve(component.rows, model);
  if (!Array.isArray(rows) || !rows.every(isObject)) return void found.push("table rows that are not a list of rows");
  for (const row of rows as Record<string, unknown>[]) {
    for (const column of columns as { key: string; kind?: string }[]) {
      const cell = row[column.key];
      if (column.kind === "action" && cell != null) checkEvent(isObject(cell) ? cell.event : null, found);
    }
  }
}

// --- the data a chart, a timeline, a flowchart or a form draws ----------------------------------------

export interface Point {
  label: string;
  value: number;
  tone?: string | null;
}
export interface TimelineStep {
  when: string;
  title: string;
  detail?: string | null;
  tone?: string | null;
}
export interface FlowNode {
  id: string;
  label: string;
  tone?: string | null;
  note?: string | null;
}
export interface FlowEdge {
  from: string;
  to: string;
}
export interface Graph {
  nodes: FlowNode[];
  edges: FlowEdge[];
}
export interface FilterField {
  name: string;
  label: string;
  phrase: string;
  options: { value: string; label: string }[];
}
export interface FilterFormSpec {
  base: string;
  submit: string;
  fields: FilterField[];
}

const isText = (v: unknown): v is string => typeof v === "string";
const isNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const listOf = (v: unknown, rule: (item: Record<string, unknown>) => boolean, most = MAX_ROWS): boolean =>
  Array.isArray(v) && v.length <= most && v.every((item) => isObject(item) && rule(item));
const toneOk = (i: Record<string, unknown>): boolean => i.tone == null || TONES.includes(i.tone as string);
const optionalText = (i: Record<string, unknown>, ...keys: string[]): boolean => keys.every((k) => i[k] == null || isText(i[k]));

const isGraph = (v: unknown): v is Graph => {
  if (!isObject(v) || !Array.isArray(v.nodes) || v.nodes.length === 0) return false;
  const nodes = v.nodes as unknown[];
  const nodeOk = (n: Record<string, unknown>) => isText(n.id) && ID.test(n.id) && isText(n.label) && toneOk(n) && optionalText(n, "note");
  if (!listOf(nodes, nodeOk, MAX_NODES)) return false;
  const known = new Set((nodes as { id: string }[]).map((n) => n.id));
  return known.size === nodes.length && listOf(v.edges ?? [], (e) => known.has(e.from as string) && known.has(e.to as string), MAX_EDGES);
};

const isFilterForm = (v: unknown): v is FilterFormSpec => {
  if (!isObject(v) || !isText(v.base) || !isText(v.submit) || !Array.isArray(v.fields) || v.fields.length === 0) return false;
  const fieldOk = (f: Record<string, unknown>) =>
    isText(f.name) &&
    ID.test(f.name) &&
    isText(f.label) &&
    isText(f.phrase) &&
    f.phrase.includes("{}") &&
    Array.isArray(f.options) &&
    f.options.length > 0 &&
    f.options.length <= MAX_OPTIONS &&
    listOf(f.options, (o) => isText(o.value) && isText(o.label));
  if (!listOf(v.fields, fieldOk, MAX_FIELDS)) return false;
  const fields = v.fields as unknown as FilterField[];
  const names = fields.map((f) => f.name);
  const longest = fields.reduce((sum, f) => sum + f.phrase.length + Math.max(...f.options.map((o) => o.label.length)), 0);
  return new Set(names).size === names.length && v.base.length + longest + 1 <= MAX_QUESTION;
};

const isPoints = (v: unknown): v is Point[] => listOf(v, (i) => isText(i.label) && isNumber(i.value) && toneOk(i));
const isTiles = (v: unknown): v is { label: string; value: string | number; hint?: string | null }[] =>
  listOf(v, (i) => isText(i.label) && (isText(i.value) || isNumber(i.value)) && optionalText(i, "hint"));
const isBadges = (v: unknown): v is { text: string; tone?: string | null }[] => listOf(v, (i) => isText(i.text) && toneOk(i));
const isFacts = (v: unknown): v is { label: string; value: string }[] => listOf(v, (i) => isText(i.label) && isText(i.value));
const isSteps = (v: unknown): v is TimelineStep[] => listOf(v, (i) => isText(i.when) && isText(i.title) && optionalText(i, "detail") && toneOk(i));

/** The data a component draws, if it is the right shape; anything else is `null` and nothing is drawn. */
export const asPoints = (v: unknown): Point[] | null => (isPoints(v) ? v : null);
export const asTiles = (v: unknown) => (isTiles(v) ? v : null);
export const asBadges = (v: unknown) => (isBadges(v) ? v : null);
export const asSteps = (v: unknown): TimelineStep[] | null => (isSteps(v) ? v : null);
export const asGraph = (v: unknown): Graph | null => (isGraph(v) ? { nodes: v.nodes, edges: v.edges ?? [] } : null);
export const asFilterForm = (v: unknown): FilterFormSpec | null => (isFilterForm(v) ? v : null);

/** What each data-showing component needs from the data it points at (the same rules the backend applies). */
const DATA_RULES: Record<string, { prop: string; problem: string; ok: (v: unknown) => boolean }> = {
  Stats: { prop: "items", problem: "tiles that are not label and value", ok: isTiles },
  Badges: { prop: "items", problem: "badges that are not text and tone", ok: isBadges },
  Facts: { prop: "items", problem: "facts that are not label and value", ok: isFacts },
  BarChart: { prop: "data", problem: "chart data that is not label and number", ok: isPoints },
  DonutChart: { prop: "data", problem: "chart data that is not label and number", ok: isPoints },
  Timeline: { prop: "items", problem: "timeline steps that are not date and title", ok: isSteps },
  Flowchart: { prop: "data", problem: "a flowchart that is not stages and arrows", ok: isGraph },
  FilterForm: { prop: "form", problem: "a filter form that is not valid", ok: isFilterForm },
};

/** The question a filter form asks for the choices made: its opening words, then a phrase per choice. */
export function filterQuestion(form: FilterFormSpec, chosen: Record<string, string>): string {
  const phrases = form.fields.flatMap((field) => {
    const option = field.options.find((o) => o.value === chosen[field.name]);
    return option ? [field.phrase.replace("{}", () => option.label)] : [];
  });
  return `${[form.base, ...phrases].join(" ")}.`;
}

function checkData(name: string, component: A2uiComponent, model: unknown, found: string[]): void {
  const rule = DATA_RULES[name];
  if (!(rule.prop in component) || !rule.ok(resolve(component[rule.prop], model))) found.push(rule.problem);
  if (name === "BarChart" && !ORIENTATIONS.includes((component.orientation ?? "horizontal") as (typeof ORIENTATIONS)[number])) {
    found.push("a chart direction that does not exist");
  }
}

function checkSurface(surface: unknown): string[] {
  if (!isObject(surface)) return ["createSurface is not an object"];
  const found: string[] = [];
  if (typeof surface.surfaceId !== "string" || !surface.surfaceId) found.push("no surfaceId");
  if (surface.catalogId !== CATALOG_ID) found.push("wrong catalog");
  const model = surface.dataModel ?? {};
  if (!isObject(model)) found.push("data model is not an object");
  const listed = surface.components;
  if (!Array.isArray(listed) || listed.length === 0 || listed.length > MAX_COMPONENTS) return [...found, "components missing or too many"];

  const byId = new Map<string, A2uiComponent>();
  for (const component of listed) {
    if (!isObject(component) || typeof component.id !== "string") {
      found.push("a component without an ID");
      continue;
    }
    const id = component.id;
    if (!ID.test(id)) found.push("an ID that is not an identifier");
    if (byId.has(id)) found.push("a repeated ID");
    byId.set(id, component as A2uiComponent);
    const name = component.component;
    if (typeof name !== "string" || !(name in CATALOG)) {
      found.push("a component that is not in the catalog");
      continue;
    }
    const allowed = [...CATALOG[name], "id", "component"];
    if (Object.keys(component).some((key) => !allowed.includes(key))) found.push(`a property ${name} does not have`);
    const tone = component.tone;
    if (tone !== undefined && !(name === "Text" ? TEXT_TONES : TONES).includes(tone as string)) found.push("a tone that does not exist");
    if (name === "Table") checkTable(component as A2uiComponent, model, found);
    if (name in DATA_RULES) checkData(name, component as A2uiComponent, model, found);
    if (name === "Button") checkEvent(isObject(component.action) ? component.action.event : null, found);
  }
  if (!byId.has("root")) return [...found, "no root component"];

  const children = new Map<string, string[]>();
  for (const [id, component] of byId) {
    const kids: unknown[] = [];
    if ("child" in component) kids.push(component.child);
    if ("children" in component) kids.push(...(Array.isArray(component.children) ? component.children : [null]));
    if (kids.some((kid) => typeof kid !== "string" || !byId.has(kid))) found.push("a child that does not exist");
    children.set(id, kids.filter((kid): kid is string => typeof kid === "string" && byId.has(kid)));
  }
  const reached = new Set<string>();
  const stack = ["root"];
  while (stack.length) {
    const id = stack.pop() as string;
    if (reached.has(id)) {
      found.push("a component used twice or a loop");
      continue;
    }
    reached.add(id);
    stack.push(...(children.get(id) ?? []));
  }
  if (reached.size !== byId.size) found.push("a component that cannot be reached from root");
  return [...new Set(found)];
}

/** What is wrong with a message from the server; an empty list means it can be used. */
export function validateMessage(message: unknown): string[] {
  if (!isObject(message)) return ["not a message"];
  const found: string[] = [];
  if (message.version !== A2UI_VERSION) found.push("wrong version");
  const kinds = Object.keys(message).filter((key) => key !== "version");
  if (kinds.length !== 1) return [...found, "a message must have exactly one kind"];
  const body = message[kinds[0]];
  switch (kinds[0]) {
    case "createSurface":
      return [...found, ...checkSurface(body)];
    case "updateDataModel":
      if (!isObject(body) || typeof body.surfaceId !== "string" || !("value" in body)) found.push("an update without a surface or a value");
      else if (body.path !== undefined && (typeof body.path !== "string" || (body.path !== "" && !body.path.startsWith("/")))) found.push("a path that is not a JSON Pointer");
      return found;
    case "deleteSurface":
      if (!isObject(body) || typeof body.surfaceId !== "string") found.push("a delete without a surface");
      return found;
    default:
      return [...found, "a message kind that is not understood"];
  }
}

// --- processing messages -------------------------------------------------------------------------

/** One message applied to the cards so far. Returns new state; a message that does not fit changes nothing. */
export function applyMessage(surfaces: Record<string, Surface>, message: A2uiMessage): Record<string, Surface> {
  if ("createSurface" in message) {
    const { surfaceId, components = [], dataModel = {}, metadata } = message.createSurface;
    if (surfaces[surfaceId]) return surfaces; // a surface ID is used once; reusing one is an error in the protocol
    const kind = isObject(metadata) && typeof metadata.kind === "string" ? metadata.kind : null;
    return { ...surfaces, [surfaceId]: { id: surfaceId, components: Object.fromEntries(components.map((c) => [c.id, c])), dataModel, kind } };
  }
  if ("updateDataModel" in message) {
    const { surfaceId, path = "/", value } = message.updateDataModel;
    const surface = surfaces[surfaceId];
    if (!surface) return surfaces;
    return { ...surfaces, [surfaceId]: { ...surface, dataModel: path === "" || path === "/" ? value : setPath(surface.dataModel, path, value) } };
  }
  const { [message.deleteSurface.surfaceId]: _gone, ...rest } = surfaces;
  void _gone;
  return rest;
}

/** Messages in the order they arrived, as the cards they make. A message that fails its checks is left out. */
export function processMessages(messages: readonly unknown[]): { surfaces: Surface[]; problems: string[] } {
  let state: Record<string, Surface> = {};
  const problems: string[] = [];
  for (const message of messages) {
    const found = validateMessage(message);
    if (found.length) problems.push(...found);
    else state = applyMessage(state, message as A2uiMessage);
  }
  return { surfaces: Object.values(state), problems };
}

/** What the cards of an answer are about, without drawing them. */
export function surfaceKinds(messages: readonly unknown[] | undefined): string[] {
  return processMessages(messages ?? []).surfaces.map((s) => s.kind ?? "");
}
