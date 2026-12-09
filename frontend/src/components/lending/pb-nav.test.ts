import { describe, expect, it } from "vitest";
import { PB_NAV } from "./pb-nav";

describe("Personal Banking menu", () => {
  it("calls the underwriting item an agent and keeps its address", () => {
    expect(PB_NAV.find((item) => item.slug === "underwriting-copilot")?.label).toBe("Underwriting agent");
  });
});
