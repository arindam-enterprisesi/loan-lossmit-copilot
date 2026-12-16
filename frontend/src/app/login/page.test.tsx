import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("next/navigation", () => ({ redirect: vi.fn(), useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/lib/backend-url", () => ({ mocksOn: () => false }));

import LoginPage, { metadata } from "./page";

describe("sign-in page", () => {
  it("carries the product name, on the page and in the tab", async () => {
    render(await LoginPage({ searchParams: Promise.resolve({}) }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("AI Loan Copilot");
    expect(metadata.title).toBe("Sign in · AI Loan Copilot");
  });
});
