import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Most screen tests run on the sample data. The app itself uses the real API unless this is "true".
process.env.NEXT_PUBLIC_USE_MOCKS ??= "true";

// Testing Library only auto-cleans when test globals are on; we import explicitly instead.
afterEach(() => {
  cleanup();
});
