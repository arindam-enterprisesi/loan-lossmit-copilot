import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ANGELA_CASE_ID, DANIEL_CASE_ID } from "@/mocks/data";
import {
  confirmProfileItemMock,
  getLatestLmMock,
  getPipelineMock,
  JOB_QUEUE_MS,
  JOB_RUN_MS,
  listPipelineEventsMock,
  overrideConditionMock,
  resetMockStore,
  signOffMock,
  startPipelineMock,
} from "@/mocks/store";
import { getPipeline, listPipelineEvents, startPipeline } from "./api";
import { actionLink, pipelineJobLabel, STAGE_NAME, startLabel } from "./pipeline";
import { toPipeline, type RealPipeline } from "./pipeline-real";
import type { Pipeline } from "./pipeline-types";

const BLOCKED = /\b(approve[sd]?|deny|denied|offer(s|ed)?|eligible|qualifies)\b/i;
const T0 = Date.parse("2026-11-24T09:00:00Z");
const DONE = JOB_QUEUE_MS + JOB_RUN_MS + 1;
const ITEMS = ["primary_reason", "onset", "duration", "intent"] as const;

const statuses = (p: Pipeline) => Object.fromEntries(p.stages.map((s) => [s.stage, s.status]));

/** A first pass to the pause, the four confirmations and the resumed pass to the report. Returns the time after it. */
function toTheEnd(): number {
  startPipelineMock(ANGELA_CASE_ID, T0);
  let now = T0 + DONE;
  getPipelineMock(ANGELA_CASE_ID, now);
  for (const key of ITEMS) confirmProfileItemMock(ANGELA_CASE_ID, { key, action: "confirm" }, now);
  now += DONE;
  getPipelineMock(ANGELA_CASE_ID, now);
  return now;
}

beforeEach(() => resetMockStore());

describe("the pipeline without a backend", () => {
  it("has run nothing before the first start", () => {
    const view = getPipelineMock(ANGELA_CASE_ID, T0);
    expect(view.run_id).toBeNull();
    expect(view.job).toBeNull();
    expect(Object.values(statuses(view)).every((s) => s === "not_started")).toBe(true);
    expect(view.stages.map((s) => s.stage)).toEqual(Object.keys(STAGE_NAME));
    expect(view.next_action).toEqual({ kind: "start", message: "Start the pipeline." });
    expect(view.rule_set?.label).toBe("illustrative");
  });

  it("answers a second start with the running job, and names the stage it is on", () => {
    const job = startPipelineMock(ANGELA_CASE_ID, T0);
    expect(startPipelineMock(ANGELA_CASE_ID, T0 + 10).id).toBe(job.id);
    const view = getPipelineMock(ANGELA_CASE_ID, T0 + JOB_QUEUE_MS + 10);
    expect(view.next_action.kind).toBe("none");
    expect(statuses(view).intake).toBe("running");
  });

  it("stops at the confirmation, and the last confirmation carries it on to the report", () => {
    startPipelineMock(ANGELA_CASE_ID, T0);
    const paused = getPipelineMock(ANGELA_CASE_ID, T0 + DONE);
    expect(statuses(paused)).toMatchObject({ budget: "done", confirmation: "waiting", rules: "not_started" });
    expect(paused.next_action.kind).toBe("confirm");

    const answers = ITEMS.map((key) => confirmProfileItemMock(ANGELA_CASE_ID, { key, action: "confirm" }, T0 + DONE));
    expect(answers.slice(0, 3).every((a) => !a.resumed_job)).toBe(true);
    expect(answers[3].resumed_job?.status).toBe("queued");

    const done = getPipelineMock(ANGELA_CASE_ID, T0 + 2 * DONE);
    expect(Object.values(statuses(done)).every((s) => s === "done")).toBe(true);
    expect(done.next_action.kind).toBe("review");
    expect(getLatestLmMock(ANGELA_CASE_ID, T0 + 2 * DONE).report).not.toBeNull();
  });

  it("an override leaves research and report out of date until they are run again", () => {
    let now = toTheEnd();
    signOffMock("lm", ANGELA_CASE_ID, undefined, now);
    overrideConditionMock(ANGELA_CASE_ID, "forbearance.hardship_temporary", { status: "met", reason: "The employer confirmed it" }, now);

    expect(statuses(getPipelineMock(ANGELA_CASE_ID, now))).toMatchObject({ rules: "done", research: "out_of_date", report: "out_of_date" });
    const stale = getLatestLmMock(ANGELA_CASE_ID, now);
    expect(stale.report_out_of_date).toBe(true);
    expect(stale.report?.status).toBe("in_review");
    expect(stale.sign_offs.map((s) => s.current)).toEqual([false]);
    expect(() => signOffMock("lm", ANGELA_CASE_ID, undefined, now)).toThrow(/Run research and report again/);

    startPipelineMock(ANGELA_CASE_ID, now);
    now += DONE;
    expect(getPipelineMock(ANGELA_CASE_ID, now).next_action.kind).toBe("review");
    const fresh = getLatestLmMock(ANGELA_CASE_ID, now);
    expect(fresh.report_out_of_date).toBe(false);
    expect(fresh.report?.version).toBe(2);
    expect(fresh.waterfall.some((o) => o.overridden)).toBe(true); // the override stays
  });

  it("logs what happened, newest first, a page at a time, in no blocked words", () => {
    const now = toTheEnd();
    const all = listPipelineEventsMock(ANGELA_CASE_ID, null, 100, now);
    expect(all.next_cursor).toBeNull();
    expect(all.events.at(-1)?.action).toBe("lm.pipeline_requested");
    const first = listPipelineEventsMock(ANGELA_CASE_ID, null, 3, now);
    const second = listPipelineEventsMock(ANGELA_CASE_ID, first.next_cursor, 100, now);
    expect([...first.events, ...second.events]).toEqual(all.events);
    expect(JSON.stringify([all, getPipelineMock(ANGELA_CASE_ID, now)])).not.toMatch(BLOCKED);
  });

  it("is not there for a loan processing case", () => {
    expect(() => getPipelineMock(DANIEL_CASE_ID, T0)).toThrow("Case not found");
  });
});

describe("the real answers", () => {
  const real: RealPipeline = {
    run_id: null,
    job: null,
    next_action: { kind: "start", message: "Start the pipeline." },
    rule_set: { name: "Sample Investor A", version: "1", label: "illustrative", banner: "Illustrative: not an actual investor's requirements." },
    stages: [{ stage: "intake", status: "not_started", reason: null, output: null, finished_at: null }],
  };

  it("are passed on as they are, with the rule set's label narrowed", () => {
    expect(toPipeline(real)).toEqual(real);
    expect(toPipeline({ ...real, rule_set: null }).rule_set).toBeNull();
    expect(toPipeline({ ...real, rule_set: { ...real.rule_set!, label: "something" } }).rule_set?.label).toBe("illustrative");
  });
});

describe("the calls", () => {
  afterEach(() => vi.useRealTimers());

  it("go to the mocks in demo mode", async () => {
    const job = await startPipeline(ANGELA_CASE_ID);
    expect(job.kind).toBe("lm_pipeline");
    expect((await getPipeline(ANGELA_CASE_ID)).job?.id).toBe(job.id);
    expect((await listPipelineEvents(ANGELA_CASE_ID)).events).toHaveLength(1);
  });
});

describe("the words on the screen", () => {
  it("name the stage a job is on, and where a person goes next", () => {
    expect(pipelineJobLabel({ status: "queued", stage: null })).toBe("Waiting to start");
    expect(pipelineJobLabel({ status: "running", stage: "hardship_reading" })).toBe("Working on: Hardship letter reading");
    expect(actionLink({ kind: "confirm", message: "" }, "loss_mitigation")?.href).toBe("/loss-mitigation/hardship-budget");
    expect(actionLink({ kind: "review", message: "" }, "loss_mitigation")?.href).toBe("/loss-mitigation/recommendation");
    expect(actionLink({ kind: "rerun", message: "" }, "loss_mitigation")).toBeNull();
    expect(startLabel(null)).toBe("Start pipeline");
    expect(startLabel({ kind: "rerun", message: "" })).toBe("Run again");
  });
});
