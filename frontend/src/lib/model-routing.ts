// "Use model routing": the person's choice, kept in this browser. When it is on, the requests that
// start model work say so (contracts/openapi.yaml, `use_model_routing`). When it is off they say
// nothing, and the server's own setting applies.
const KEY = "use-model-routing";
const CHANGED = "model-routing-changed";

// Used when the browser gives no storage (blocked, or a test without one): kept for this page only.
let unstored = false;

export function routingOn(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(KEY) === "true";
  } catch {
    return unstored;
  }
}

export function setRouting(on: boolean): void {
  try {
    window.localStorage.setItem(KEY, String(on));
  } catch {
    unstored = on;
  }
  window.dispatchEvent(new Event(CHANGED));
}

export function subscribeRouting(onChange: () => void): () => void {
  window.addEventListener(CHANGED, onChange);
  window.addEventListener("storage", onChange); // changed in another tab
  return () => {
    window.removeEventListener(CHANGED, onChange);
    window.removeEventListener("storage", onChange);
  };
}

/** A path that starts an agent run, with the choice as a query parameter. */
export function routedPath(path: string): string {
  if (!routingOn()) return path;
  return `${path}${path.includes("?") ? "&" : "?"}use_model_routing=true`;
}

/** A question's request body, with the choice. */
export function routedBody<T extends object>(body: T): T & { use_model_routing?: boolean } {
  return routingOn() ? { ...body, use_model_routing: true } : body;
}
