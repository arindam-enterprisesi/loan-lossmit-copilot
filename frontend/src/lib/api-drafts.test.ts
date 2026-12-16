import { afterEach, describe, expect, it, vi } from "vitest";
import type { RealDraft } from "./drafts-real";
import { toDraft } from "./drafts-real";

// api.ts reads NEXT_PUBLIC_USE_MOCKS once when it loads, so each test loads a fresh copy.
const loadApi = async () => {
  vi.stubEnv("NEXT_PUBLIC_USE_MOCKS", "false");
  vi.resetModules();
  return import("./api");
};

const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const real: RealDraft = {
  id: "d1",
  type: "missing_document_request",
  state: "draft",
  writing: false,
  out_of_date: false,
  version: 1,
  borrower_facing: true,
  template: { id: "lm-missing-document-request", version: "1", label: "something else", settings_version: "1" },
  sections: [],
  facts: [],
  check_results: [],
  release_blockers: ["not_reviewed"],
  actions: [],
  history: [],
  job: null,
  notice: "The system does not send this document.",
};

describe("toDraft", () => {
  it("shows a template as illustrative unless the backend calls it authoritative", () => {
    expect(toDraft(real).template?.label).toBe("illustrative");
    expect(toDraft({ ...real, template: { ...real.template!, label: "authoritative" } }).template?.label).toBe("authoritative");
    expect(toDraft({ ...real, template: null }).template).toBeNull();
  });
});

describe("the case communications, real mode", () => {
  it("calls the seven endpoints as the contract names them", async () => {
    const release = { copy_text: "Dear", notice: real.notice, draft: real };
    const answers = [
      reply(202, { job: { id: "j1" }, draft_id: "d1" }),
      reply(200, { types: [], drafts: [], notice: real.notice }),
      reply(200, real),
      reply(200, real),
      reply(202, { job: { id: "j2" } }),
      reply(200, real),
      reply(200, release),
    ];
    const fetchMock = vi.fn();
    for (const answer of answers) fetchMock.mockResolvedValueOnce(answer);
    vi.stubGlobal("fetch", fetchMock);
    const api = await loadApi();

    await api.createDraft("c1", "missing_document_request");
    await api.listDrafts("c1");
    await api.getDraft("c1", "d1");
    await api.editDraftSection("c1", "d1", "why_needed", "Text.", 1);
    expect(await api.regenerateDraftSection("c1", "d1", "why_needed")).toEqual({ id: "j2" });
    await api.reviewDraft("c1", "d1", 2);
    expect((await api.releaseDraft("c1", "d1", 2)).copy_text).toBe("Dear");

    const base = "/api/proxy/cases/c1/drafts";
    expect(fetchMock.mock.calls.map(([url, init]) => [init?.method ?? "GET", url, init?.body ? JSON.parse(init.body) : undefined])).toEqual([
      ["POST", base, { type: "missing_document_request" }],
      ["GET", base, undefined],
      ["GET", `${base}/d1`, undefined],
      ["PATCH", `${base}/d1/sections/why_needed`, { text: "Text.", version: 1 }],
      ["POST", `${base}/d1/sections/why_needed/regenerate`, undefined],
      ["POST", `${base}/d1/review`, { version: 2 }],
      ["POST", `${base}/d1/release`, { version: 2 }],
    ]);
  });

  it("passes a refusal on in the backend's words", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(409, { code: "failed_checks", message: "A check is unresolved." })));
    const { releaseDraft } = await loadApi();
    await expect(releaseDraft("c1", "d1", 1)).rejects.toMatchObject({ status: 409, message: "A check is unresolved." });
  });
});
