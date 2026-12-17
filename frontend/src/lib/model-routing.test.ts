import { afterEach, describe, expect, it } from "vitest";
import { routedBody, routedPath, routingOn, setRouting } from "./model-routing";

describe("use model routing", () => {
  afterEach(() => setRouting(false));

  it("adds nothing while it is off", () => {
    expect(routingOn()).toBe(false);
    expect(routedPath("/cases/1/lm-pipeline")).toBe("/cases/1/lm-pipeline");
    expect(routedBody({ question: "q" })).toEqual({ question: "q" });
  });

  it("says so on paths and bodies once it is on", () => {
    setRouting(true);
    expect(routedPath("/cases/1/lm-pipeline")).toBe("/cases/1/lm-pipeline?use_model_routing=true");
    expect(routedPath("/x?a=1")).toBe("/x?a=1&use_model_routing=true");
    expect(routedBody({ question: "q" })).toEqual({ question: "q", use_model_routing: true });
  });
});
