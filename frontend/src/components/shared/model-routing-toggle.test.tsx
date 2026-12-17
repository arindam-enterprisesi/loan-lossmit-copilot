import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { routingOn, setRouting } from "@/lib/model-routing";
import { ModelRoutingToggle } from "./model-routing-toggle";

describe("ModelRoutingToggle", () => {
  afterEach(() => setRouting(false));

  it("starts off and remembers what was chosen", () => {
    render(<ModelRoutingToggle />);
    const box = screen.getByRole("checkbox", { name: "Use model routing" });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    expect(box).toBeChecked();
    expect(routingOn()).toBe(true);
  });
});
