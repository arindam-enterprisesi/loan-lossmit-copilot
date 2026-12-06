// In-memory stand-in for the backend document endpoints while NEXT_PUBLIC_USE_MOCKS=true.
// It mirrors the contract rules the screens depend on (409 on a stale version, 422 on a missing
// reason, corrections keep original_value) so the UI is built against real behaviour. A page reload
// resets it. It is replaced by the real API, never extended with business logic.
import { holdingItems } from "@/lib/clock";
import type { ComplianceClock, HoldOverrideRequest } from "@/lib/clock-types";
import { ApiError } from "@/lib/api-error";
import type { ChecklistResult } from "@/lib/completeness";
import { DOCUMENT_TYPES, TYPE_REASON_MAX } from "@/lib/documents";
import type {
  DocumentSummary,
  DocumentType,
  Extraction,
  Field,
  FieldReview,
  Flag,
  Job,
} from "@/lib/types";
import type {
  BudgetAdjustmentRequest,
  HardshipAssessment,
  ProfileConfirmation,
} from "@/lib/hardship-types";
import type {
  AssetAnalysis,
  LoanScenario,
  LoanScenarioInput,
  ObligationReview,
  TransactionReview,
} from "@/lib/assets-types";
import type { FeedbackRating, GuidelineAnswer, GuidelineFeedback, GuidelinePassage, GuidelineSource } from "@/lib/guidelines-types";
import type { IncomeAnalysis, IncomeDecision } from "@/lib/income-types";
import {
  applyObligationReview,
  applyTransactionReview,
  buildDanielAssets,
  checkScenario,
  DEFAULT_CANDIDATE,
  DEFAULT_OVERTIME,
  hasAssetSeed,
  seededScenario,
  type AssetRun,
} from "./assets";
import type {
  AnnotationRequest,
  ConditionAddRequest,
  ConditionDecisionRequest,
  LmRecommendation,
  OverrideRequest,
  SignOffResult,
  UnderwritingReport,
} from "@/lib/copilot-types";
import type { AuditPage, AuditQuery } from "@/lib/audit-types";
import type { Pipeline, PipelineEvent, PipelineEventPage } from "@/lib/pipeline-types";
import type { Draft, DraftAccepted, DraftList, DraftRelease, DraftType } from "@/lib/drafts-types";
import { BLOCKER_TEXT, DRAFT_ORDER, NOT_SENT } from "@/lib/drafts";
import { copyText, draftView, nextVersion, type MockDraft } from "./drafts";
import { MOCK_ACTOR, queryAudit, seedAudit, type MockAuditEvent } from "./audit";
import { applyOverride, buildCompleteness } from "./completeness";
import {
  addAnnotation,
  addCondition,
  decideCondition,
  overrideCondition,
  recommendationAt, returnReview,
  rerunAgent,
  signOff,
  startRun,
  underwritingAt,
  type CopilotKind,
  type CopilotRun,
  RULE_SET,
  writtenAgain,
} from "./copilot";
import { buildGuidelineAnswer, getMockPassage, mockSources, type AskInput } from "./guidelines";
import { ANGELA_CASE_ID, DANIEL_CASE_ID, mockCases, mockDocuments } from "./data";
import type { CaseEvent, CaseEventRequest, Intake } from "@/lib/intake-types";
import { buildClock, timingAction, type MockTimingAction } from "./clock";
import { addEvent, buildIntake } from "./intake";
import { applyBudgetAdjustment, applyConfirmation, buildAngelaHardship, hasHardshipSeed } from "./hardship";
import { MOCK_PAGE_IMAGES, PAYSTUB_DOC_ID, seedExtractions } from "./extraction";
import { applyIncomeDecision, buildDanielIncome, hasIncomeSeed } from "./income";
import { AFTER_THE_PAUSE, BEFORE_THE_PAUSE, buildPipeline, finishedEvents, pageEvents, pipelineEvent, type MockPipelineRun } from "./pipeline";

/** Job timing: waits in the queue, then runs. Exported so tests can step through it. */
export const JOB_QUEUE_MS = 600;
export const JOB_RUN_MS = 3000;

type JobKind = "document_processing" | "income_analysis" | "hardship_assessment" | "asset_analysis" | "lm_pipeline" | "lm_draft";

interface MockJob {
  id: string;
  kind: JobKind;
  createdAtMs: number;
  /** Documents being read (document jobs). Empty for an income or hardship run. */
  documentIds: string[];
  /** The case an income, hardship or asset run belongs to. */
  caseId?: string;
  /** What an asset run read when it started: the loan scenario and the candidate income. */
  assetRun?: AssetRun;
  /** The steps this job names while it runs, when its kind alone does not say. */
  stages?: readonly string[];
  finalized: boolean;
}

/** One recorded change of document type. The real backend keeps this in its audit store. */
export interface TypeChange {
  documentId: string;
  from: DocumentType | null;
  to: DocumentType;
  reason: string | null;
  at: string;
}

interface StoreState {
  documents: DocumentSummary[];
  extractions: Map<string, Extraction>;
  jobs: Map<string, MockJob>;
  typeChanges: TypeChange[];
  /** Latest income analysis per case, set when a run's job finishes. */
  incomes: Map<string, IncomeAnalysis>;
  /** Latest completeness result per case, set when the checklist is run. */
  completeness: Map<string, ChecklistResult>;
  /** Latest hardship assessment per case, set when a run's job finishes. */
  hardship: Map<string, HardshipAssessment>;
  /** The sample loan entered for a case. Daniel's is there from the start, as the demo seed would leave it. */
  scenarios: Map<string, LoanScenario>;
  /** Latest asset and liability analysis per case, with what the run read, set when a run's job finishes. */
  assets: Map<string, { analysis: AssetAnalysis; run: AssetRun }>;
  /** Every answer the guideline assistant gave, and the feedback on each. */
  guidelineAnswers: Map<string, GuidelineAnswer>;
  guidelineFeedback: Map<string, GuidelineFeedback>;
  /** The latest agent run per feature and case ("underwriting:{case}" or "lm:{case}"), with what a reviewer did to it. */
  copilot: Map<string, CopilotRun>;
  /** Which of those have been run before: only the first run of a case has the demo's failed Critic. */
  copilotRan: Set<string>;
  /** The newest pipeline run per case, and what its log holds (oldest first). */
  pipelines: Map<string, MockPipelineRun>;
  /** The case communications, one per case and type, keyed by draft ID. */
  drafts: Map<string, MockDraft & { caseId: string; change?: string }>;
  pipelineLogs: Map<string, PipelineEvent[]>;
  /** The dates recorded on each case, earlier values included. */
  caseEvents: Map<string, CaseEvent[]>;
  /** What a person did about timing items, by case. */
  timingActions: Map<string, MockTimingAction[]>;
  /** Every event in the audit trail, oldest first. Only ever added to. */
  audit: MockAuditEvent[];
  counter: number;
}

function createState(): StoreState {
  return {
    documents: structuredClone(mockDocuments),
    extractions: new Map(structuredClone(seedExtractions).map((e) => [e.document_id, e])),
    jobs: new Map(),
    typeChanges: [],
    incomes: new Map(),
    completeness: new Map(),
    hardship: new Map(),
    scenarios: new Map(
      [DANIEL_CASE_ID].flatMap((id) => {
        const seeded = seededScenario(id);
        return seeded ? [[id, seeded] as [string, LoanScenario]] : [];
      }),
    ),
    assets: new Map(),
    guidelineAnswers: new Map(),
    guidelineFeedback: new Map(),
    copilot: new Map(),
    copilotRan: new Set(),
    pipelines: new Map(),
    drafts: new Map(),
    pipelineLogs: new Map(),
    caseEvents: new Map(),
    timingActions: new Map(),
    audit: seedAudit(),
    counter: 0,
  };
}

let state = createState();

/** Back to the seed data. Used by tests. */
export function resetMockStore(): void {
  state = createState();
}

const newId = (prefix: string): string =>
  `${prefix}0000000-0000-4000-8000-${String(++state.counter).padStart(12, "0")}`;

const find = (caseId: string, documentId: string): DocumentSummary => {
  const doc = state.documents.find((d) => d.id === documentId && d.case_id === caseId);
  if (!doc) throw new ApiError(404, "Document not found");
  return doc;
};

const iso = (ms: number): string => new Date(ms).toISOString();

interface AuditNote {
  entityId?: string | null;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  reason?: string | null;
}

/** Adds one event to the audit trail, as the backend does for every review action. Events are never changed or removed. */
function logAudit(caseId: string, action: string, entityType: string, note: AuditNote, now: number): void {
  const pillar = mockCases.find((c) => c.id === caseId)?.pillar;
  state.audit.push({
    id: state.audit.length + 1,
    case_id: caseId,
    at: iso(now),
    actor_name: MOCK_ACTOR,
    role: pillar === "loss_mitigation" ? "loss_mitigation" : "underwriter",
    action,
    entity_type: entityType,
    entity_id: note.entityId ?? null,
    before: note.before ?? null,
    after: note.after ?? null,
    reason: note.reason?.trim() || null,
  });
}

/** GET /cases/{id}/audit: the case's events, newest first, filtered and paged like the backend does. */
export function listAuditMock(caseId: string, query: AuditQuery = {}): AuditPage {
  return queryAudit(state.audit, caseId, query);
}

export function listDocumentsMock(caseId: string, needsReview?: boolean): DocumentSummary[] {
  return structuredClone(
    state.documents.filter((d) => d.case_id === caseId && (!needsReview || d.flags.length > 0)),
  );
}

/** Rough file-name guess so an uploaded "paystub.pdf" lands as a pay stub. The real classifier is the backend's. */
export function guessType(fileName: string): DocumentType | null {
  const n = fileName.toLowerCase();
  if (/mortgage/.test(n)) return "mortgage_statement";
  if (/pay.?stub|payslip/.test(n)) return "pay_stub";
  if (/bank|statement/.test(n)) return "bank_statement";
  if (/w-?2/.test(n)) return "w2";
  if (/1040|tax/.test(n)) return "tax_return_1040";
  if (/credit/.test(n)) return "credit_report";
  if (/hardship/.test(n)) return "hardship_letter";
  if (/benefit/.test(n)) return "benefits_letter";
  if (/bill|utility/.test(n)) return "expense_bill";
  return null;
}

const typeNeededFlag: Flag = {
  code: "DI-W501",
  severity: "warning",
  message: "The type could not be told with certainty. Choose a type to continue.",
};

function basicExtraction(doc: DocumentSummary): Extraction {
  const f = (name: string, value: string): Field => ({
    name,
    value,
    original_value: value,
    certainty: "medium",
    flags: [],
    evidence: { document_id: doc.id, page: 1, line_ids: [] },
    review_status: "unreviewed",
    reviewed_by: null,
    reviewed_at: null,
    review_reason: null,
    version: 1,
  });
  const fields: Field[] = [];
  if (doc.owner) fields.push(f("owner_name", doc.owner));
  if (doc.period_start) fields.push(f("period_start", doc.period_start));
  if (doc.period_end) fields.push(f("period_end", doc.period_end));
  return {
    document_id: doc.id,
    doc_type: doc.doc_type ?? "unrecognized",
    fields,
    flags: [],
    summary: doc.summary ?? null,
    prompt_id: "extract@1",
    provider: "mock",
    model: "mock",
  };
}

/**
 * What a finished job leaves behind for one document. An uploaded pay stub gets a copy of the demo
 * story's pay stub reading (net pay flagged), so the whole upload, review and correct flow can be
 * tried. Anything else gets a basic reading. The real reading is the backend's.
 */
function extractionFor(doc: DocumentSummary): Extraction {
  const seed = doc.doc_type === "pay_stub" ? seedExtractions.find((e) => e.document_id === PAYSTUB_DOC_ID) : undefined;
  if (!seed) return basicExtraction(doc);
  const copy = structuredClone(seed);
  copy.document_id = doc.id;
  for (const f of copy.fields) {
    if (f.evidence) f.evidence.document_id = doc.id;
    for (const flag of f.flags) if (flag.evidence) flag.evidence.document_id = doc.id;
  }
  return copy;
}

/** Open field flags plus the document-level flags decide what the document list shows. */
function refreshDocument(doc: DocumentSummary, extraction: Extraction): void {
  const open = extraction.fields.filter((f) => f.flags.length > 0 && f.review_status === "unreviewed");
  doc.flags = [...extraction.flags, ...open.flatMap((f) => f.flags)];
  doc.status = doc.flags.length > 0 ? "needs_review" : "reviewed";
}

/** What the worker does when a job finishes: settle each document in the job, or store the income run. */
// ---- The loss mitigation pipeline ------------------------------------------------------------------

function logPipeline(caseId: string, ...events: PipelineEvent[]): void {
  state.pipelineLogs.set(caseId, [...(state.pipelineLogs.get(caseId) ?? []), ...events]);
}

const allConfirmed = (caseId: string): boolean => state.hardship.get(caseId)?.profile.every((item) => item.review !== null) ?? false;

/** What a pipeline job leaves behind when it ends: the letter reading, or the report. */
function finishPipeline(job: MockJob, caseId: string): void {
  const run = state.pipelines.get(caseId);
  if (!run || run.jobId !== job.id) return;
  const at = job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS;
  if (run.half === "to_pause") {
    if (!run.noLetter && !state.hardship.has(caseId)) state.hardship.set(caseId, buildAngelaHardship(iso(at)));
  } else {
    const key = copilotKey("lm", caseId);
    const earlier = state.copilot.get(key);
    if (earlier) writtenAgain(earlier);
    else {
      // The report is there as soon as the job ends, so its run is dated well before it.
      state.copilot.set(key, startRun("lm", caseId, at - 60_000, false));
      state.copilotRan.add(key);
    }
  }
  logPipeline(caseId, ...finishedEvents(run, at));
}

function requireLmCase(caseId: string): void {
  if (mockCases.find((c) => c.id === caseId)?.pillar !== "loss_mitigation") throw new ApiError(404, "Case not found");
}

/** POST .../lm-pipeline: starts or continues. While one is queued or running it answers with that job. */
export function startPipelineMock(caseId: string, now: number = Date.now()): Job {
  requireLmCase(caseId);
  const existing = state.pipelines.get(caseId);
  if (existing) {
    const current = getJobMock(existing.jobId, now);
    if (current.status === "queued" || current.status === "running") return current;
  }
  const noLetter = !hasHardshipSeed(caseId);
  const half = !noLetter && allConfirmed(caseId) ? "to_report" : "to_pause";
  const job = createJob([], now, "lm_pipeline", caseId, undefined, half === "to_pause" ? BEFORE_THE_PAUSE : AFTER_THE_PAUSE);
  state.pipelines.set(caseId, { runId: existing?.runId ?? newId("e"), jobId: job.id, half, noLetter });
  logPipeline(caseId, pipelineEvent("lm.pipeline_requested", "loss_mitigation", "lm.pipeline_requested", now));
  return job;
}

/** GET .../intake: only Angela has a loan record in the demo data. */
export function getIntakeMock(caseId: string): Intake {
  requireLmCase(caseId);
  return buildIntake(caseId === ANGELA_CASE_ID, RULE_SET, state.caseEvents.get(caseId) ?? []);
}

/** POST .../events: records or corrects a date, and writes it to both logs. */
export function recordCaseEventMock(caseId: string, request: CaseEventRequest, now: number = Date.now()): Intake {
  requireLmCase(caseId);
  const id = newId("f");
  state.caseEvents.set(caseId, addEvent(state.caseEvents.get(caseId) ?? [], request, id, iso(now)));
  const action = request.corrects ? "lm.event_corrected" : "lm.event_recorded";
  logAudit(caseId, action, "case_event", { entityId: id, after: { kind: request.kind }, reason: request.reason ?? null }, now);
  logPipeline(caseId, pipelineEvent(action, "loss_mitigation", `${action}: kind ${request.kind}`, now));
  return getIntakeMock(caseId);
}

/** GET .../compliance-clock: the sample items for the dates recorded on the case. */
export function getComplianceClockMock(caseId: string, now: number = Date.now()): ComplianceClock {
  requireLmCase(caseId);
  return buildClock(caseId === ANGELA_CASE_ID, state.caseEvents.get(caseId) ?? [], state.timingActions.get(caseId) ?? [], iso(now).slice(0, 10));
}

function recordTiming(caseId: string, itemId: string, reason: string, now: number, override?: HoldOverrideRequest): ComplianceClock {
  const added = timingAction(getComplianceClockMock(caseId, now), itemId, reason, iso(now), override);
  state.timingActions.set(caseId, [...(state.timingActions.get(caseId) ?? []), added]);
  const action = override ? "lm.timing_hold_overridden" : "lm.timing_dealt_with";
  logAudit(caseId, action, "timing_item", { entityId: itemId, reason }, now);
  logPipeline(caseId, pipelineEvent(action, "loss_mitigation", action, now));
  return getComplianceClockMock(caseId, now);
}

export const markTimingDealtWithMock = (caseId: string, itemId: string, reason: string, now: number = Date.now()): ComplianceClock =>
  recordTiming(caseId, itemId, reason, now);

export const overrideTimingHoldMock = (caseId: string, itemId: string, request: HoldOverrideRequest, now: number = Date.now()): ComplianceClock =>
  recordTiming(caseId, itemId, request.reason, now, request);

/** GET .../lm-pipeline: where the case stands. */
export function getPipelineMock(caseId: string, now: number = Date.now()): Pipeline {
  requireLmCase(caseId);
  const run = state.pipelines.get(caseId) ?? null;
  const job = run ? getJobMock(run.jobId, now) : null;
  const report = state.copilot.get(copilotKey("lm", caseId));
  return buildPipeline({
    run,
    job,
    confirmed: allConfirmed(caseId),
    outOfDate: Boolean(report?.outOfDate),
    signedOff: report?.reportStatus === "signed_off" && !report.outOfDate,
    ruleSet: RULE_SET,
  });
}

/** GET .../lm-pipeline/events: newest first. */
export function listPipelineEventsMock(caseId: string, cursor: string | null = null, limit = 50, now: number = Date.now()): PipelineEventPage {
  requireLmCase(caseId);
  const run = state.pipelines.get(caseId);
  if (run) getJobMock(run.jobId, now); // a job that has ended adds its events
  return pageEvents(state.pipelineLogs.get(caseId) ?? [], cursor, limit);
}

// ---- Case communications ----------------------------------------------------------------------------

const missingIsAvailable = (caseId: string): boolean => (state.completeness.get(caseId)?.outstanding.length ?? 0) > 0 || state.pipelines.has(caseId);

/** Why a type cannot be drafted yet, or null if it can. */
function draftUnavailable(caseId: string, type: DraftType): string | null {
  if (type === "missing_document_request") return missingIsAvailable(caseId) ? null : "Completeness has not run for this case.";
  return state.copilot.has(copilotKey("lm", caseId)) ? null : "The case has no report yet.";
}

function finishDraft(job: MockJob): void {
  const draft = [...state.drafts.values()].find((d) => d.jobId === job.id);
  if (!draft) return;
  const at = iso(job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS);
  // Drafting one section again keeps the others; the mock gives it the sample text back.
  draft.versions.push(nextVersion(draft, draft.change ? "regenerated" : draft.versions.length ? "regenerated" : "generated", at));
}

function requireDraft(caseId: string, draftId: string) {
  requireLmCase(caseId);
  const draft = state.drafts.get(draftId);
  if (!draft || draft.caseId !== caseId) throw new ApiError(404, "Draft not found");
  return draft;
}

function mockDraftView(draft: MockDraft & { caseId: string }, now: number): Draft {
  const job = getJobMock(draft.jobId, now);
  const outOfDate = draft.type !== "missing_document_request" && Boolean(state.copilot.get(copilotKey("lm", draft.caseId))?.outOfDate);
  const held = holdingItems(getComplianceClockMock(draft.caseId, now), "release", draft.type).length > 0;
  return draftView(draft, job, outOfDate, held);
}

export function createDraftMock(caseId: string, type: DraftType, now: number = Date.now()): DraftAccepted {
  requireLmCase(caseId);
  const reason = draftUnavailable(caseId, type);
  if (reason) throw new ApiError(409, reason);
  let draft = [...state.drafts.values()].find((d) => d.caseId === caseId && d.type === type);
  if (draft) {
    const current = getJobMock(draft.jobId, now);
    if (current.status === "queued" || current.status === "running") return { job: current, draft_id: draft.id };
  }
  const job = createJob([], now, "lm_draft", caseId);
  if (draft) Object.assign(draft, { jobId: job.id, change: undefined });
  else {
    draft = { id: newId("d"), caseId, type, jobId: job.id, versions: [], actions: [] };
    state.drafts.set(draft.id, draft);
  }
  logAudit(caseId, "lm.draft_requested", "draft", { entityId: draft.id }, now);
  return { job, draft_id: draft.id };
}

export function listDraftsMock(caseId: string, now: number = Date.now()): DraftList {
  requireLmCase(caseId);
  const held = [...state.drafts.values()].filter((d) => d.caseId === caseId);
  return {
    types: DRAFT_ORDER.map((type) => {
      const reason = draftUnavailable(caseId, type);
      return { type, available: reason === null, reason, draft_id: held.find((d) => d.type === type)?.id ?? null };
    }),
    drafts: held.map((d) => {
      const { id, type, state: s, writing, out_of_date, version } = mockDraftView(d, now);
      return { id, type, state: s, writing, out_of_date, version };
    }),
    notice: NOT_SENT,
  };
}

export function getDraftMock(caseId: string, draftId: string, now: number = Date.now()): Draft {
  return mockDraftView(requireDraft(caseId, draftId), now);
}

function draftAt(caseId: string, draftId: string, version: number, now: number) {
  const draft = requireDraft(caseId, draftId);
  getJobMock(draft.jobId, now); // a job that has ended adds its version
  if (draft.versions.at(-1)?.version !== version) throw new ApiError(409, "The draft has changed since you opened it. Reload it.");
  return draft;
}

function freeSection(draft: MockDraft, sectionId: string): void {
  const found = draft.versions.at(-1)?.sections.find((s) => s.id === sectionId);
  if (!found) throw new ApiError(404, "The draft has no such section");
  if (!found.editable) throw new ApiError(422, "Only the sections written for the draft can change.");
}

export function editDraftSectionMock(caseId: string, draftId: string, sectionId: string, text: string, version: number, now: number = Date.now()): Draft {
  const draft = draftAt(caseId, draftId, version, now);
  freeSection(draft, sectionId);
  draft.versions.push(nextVersion(draft, "edited", iso(now), { id: sectionId, text: text.trim() }));
  logAudit(caseId, "lm.draft_edited", "draft", { entityId: draftId }, now);
  return mockDraftView(draft, now);
}

export function regenerateDraftSectionMock(caseId: string, draftId: string, sectionId: string, now: number = Date.now()): Job {
  const draft = requireDraft(caseId, draftId);
  getJobMock(draft.jobId, now);
  freeSection(draft, sectionId);
  const job = createJob([], now, "lm_draft", caseId);
  Object.assign(draft, { jobId: job.id, change: sectionId });
  return job;
}

export function reviewDraftMock(caseId: string, draftId: string, version: number, now: number = Date.now()): Draft {
  const draft = draftAt(caseId, draftId, version, now);
  draft.actions.push({ kind: "reviewed", version, at: iso(now) });
  logAudit(caseId, "lm.draft_reviewed", "draft", { entityId: draftId }, now);
  return mockDraftView(draft, now);
}

export function releaseDraftMock(caseId: string, draftId: string, version: number, now: number = Date.now()): DraftRelease {
  const draft = draftAt(caseId, draftId, version, now);
  const [blocker] = mockDraftView(draft, now).release_blockers;
  if (blocker) throw new ApiError(409, BLOCKER_TEXT[blocker]);
  draft.actions.push({ kind: "released", version, at: iso(now) });
  logAudit(caseId, "lm.draft_released", "draft", { entityId: draftId }, now);
  return { copy_text: copyText(draft.type, draft.versions.at(-1)?.sections ?? []), notice: NOT_SENT, draft: mockDraftView(draft, now) };
}

function finalizeJob(job: MockJob): void {
  if (job.kind === "lm_draft") {
    finishDraft(job);
    job.finalized = true;
    return;
  }
  if (job.kind === "lm_pipeline" && job.caseId) {
    finishPipeline(job, job.caseId);
    job.finalized = true;
    return;
  }
  if (job.kind === "income_analysis" && job.caseId) {
    state.incomes.set(job.caseId, buildDanielIncome(iso(job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS)));
    job.finalized = true;
    return;
  }
  if (job.kind === "asset_analysis" && job.caseId && job.assetRun) {
    const at = iso(job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS);
    state.assets.set(job.caseId, { analysis: buildDanielAssets(job.assetRun, at, newId("a")), run: job.assetRun });
    job.finalized = true;
    return;
  }
  if (job.kind === "hardship_assessment" && job.caseId) {
    state.hardship.set(job.caseId, buildAngelaHardship(iso(job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS)));
    job.finalized = true;
    return;
  }
  for (const id of job.documentIds) {
    const doc = state.documents.find((d) => d.id === id);
    if (!doc) continue;
    if (!doc.doc_type) {
      doc.status = "type_needed";
      doc.type_certainty = "low";
      doc.flags = [typeNeededFlag];
      continue;
    }
    doc.type_certainty = doc.declared_type ? "high" : "medium";
    doc.page_count = doc.page_count ?? 1;
    const extraction = extractionFor(doc);
    state.extractions.set(doc.id, extraction);
    doc.status = "needs_review"; // fresh extraction: waits for a person to look at it
    doc.flags = [...extraction.flags, ...extraction.fields.flatMap((f) => f.flags)];
  }
  job.finalized = true;
}

function createJob(
  documentIds: string[],
  now: number,
  kind: JobKind = "document_processing",
  caseId?: string,
  assetRun?: AssetRun,
  stages?: readonly string[],
): Job {
  const job: MockJob = { id: newId("b"), kind, createdAtMs: now, documentIds, caseId, assetRun, stages, finalized: false };
  state.jobs.set(job.id, job);
  return jobView(job, now);
}

const STAGES: Record<JobKind, readonly string[]> = {
  document_processing: ["ocr", "classify", "extract", "checks"],
  income_analysis: ["gather", "calculate", "explain", "checks"],
  hardship_assessment: ["read", "compare", "budget", "checks"],
  asset_analysis: ["read", "label", "compute", "checks"],
  lm_pipeline: BEFORE_THE_PAUSE,
  lm_draft: ["drafting"],
};

function jobView(job: MockJob, now: number): Job {
  const elapsed = now - job.createdAtMs;
  let status: Job["status"] = "queued";
  let progress = 0;
  let stage: string | null = null;
  if (elapsed >= JOB_QUEUE_MS + JOB_RUN_MS) {
    status = "succeeded";
    progress = 1;
  } else if (elapsed >= JOB_QUEUE_MS) {
    status = "running";
    progress = Math.round(((elapsed - JOB_QUEUE_MS) / JOB_RUN_MS) * 100) / 100;
    const stages = job.stages ?? STAGES[job.kind];
    stage = stages[Math.min(stages.length - 1, Math.floor(progress * stages.length))];
  }
  return {
    id: job.id,
    kind: job.kind,
    status,
    progress,
    stage,
    error: null,
    created_at: iso(job.createdAtMs),
    updated_at: iso(Math.min(now, job.createdAtMs + JOB_QUEUE_MS + JOB_RUN_MS)),
  };
}

export function getJobMock(jobId: string, now: number = Date.now()): Job {
  const job = state.jobs.get(jobId);
  if (!job) throw new ApiError(404, "Job not found");
  const view = jobView(job, now);
  if (view.status === "succeeded" && !job.finalized) finalizeJob(job);
  return view;
}

export function uploadMock(
  caseId: string,
  fileNames: string[],
  declaredType: DocumentType | "auto",
  now: number = Date.now(),
): { documents: DocumentSummary[]; job: Job } {
  const declared = declaredType === "auto" ? null : declaredType;
  const created: DocumentSummary[] = fileNames.map((file_name) => ({
    id: newId("e"),
    case_id: caseId,
    file_name,
    declared_type: declared,
    doc_type: declared ?? guessType(file_name),
    type_certainty: null,
    status: "processing",
    page_count: null,
    owner: null,
    summary: null,
    flags: [],
    uploaded_at: iso(now),
  }));
  state.documents.push(...created);
  for (const d of created) logAudit(caseId, "document.uploaded", "document", { entityId: d.id, after: { file_name: d.file_name } }, now);
  const job = createJob(
    created.map((d) => d.id),
    now,
  );
  return { documents: structuredClone(created), job };
}

export function setDocumentTypeMock(
  caseId: string,
  documentId: string,
  docType: DocumentType,
  reason?: string,
  now: number = Date.now(),
): { document: DocumentSummary; job?: Job } {
  const doc = find(caseId, documentId);
  if (!DOCUMENT_TYPES.includes(docType)) throw new ApiError(422, "Unknown document type");
  if (reason && reason.length > TYPE_REASON_MAX) {
    throw new ApiError(422, `The reason can be at most ${TYPE_REASON_MAX} characters`);
  }
  if (doc.doc_type === docType && doc.status !== "type_needed") {
    return { document: structuredClone(doc) };
  }
  state.typeChanges.push({
    documentId: doc.id,
    from: doc.doc_type ?? null,
    to: docType,
    reason: reason ?? null,
    at: iso(now),
  });
  logAudit(caseId, "document.type_set", "document", { entityId: doc.id, before: { doc_type: doc.doc_type ?? null }, after: { doc_type: docType }, reason }, now);
  doc.doc_type = docType;
  doc.type_certainty = "high";
  doc.status = "processing";
  doc.flags = [];
  state.extractions.delete(doc.id);
  const job = createJob([doc.id], now);
  return { document: structuredClone(doc), job };
}

/** The recorded type changes, oldest first. Used by tests; the screens never read it. */
export function typeChangesMock(): TypeChange[] {
  return structuredClone(state.typeChanges);
}

export function getExtractionMock(caseId: string, documentId: string): Extraction {
  const doc = find(caseId, documentId);
  const existing = state.extractions.get(doc.id);
  if (existing) return structuredClone(existing);
  if (doc.status === "reviewed") {
    const basic = basicExtraction(doc);
    state.extractions.set(doc.id, basic);
    return structuredClone(basic);
  }
  throw new ApiError(404, "No extraction yet for this document");
}

export function reviewFieldMock(
  caseId: string,
  documentId: string,
  fieldName: string,
  review: FieldReview,
  now: number = Date.now(),
): Field {
  const doc = find(caseId, documentId);
  const extraction = state.extractions.get(doc.id);
  const target = extraction?.fields.find((f) => f.name === fieldName);
  if (!extraction || !target) throw new ApiError(404, "Field not found");

  if (review.expected_version !== target.version) {
    throw new ApiError(409, "This value changed since it was loaded");
  }
  if (review.action === "correct" && !review.value?.trim()) throw new ApiError(422, "A corrected value is required");
  if (review.action !== "confirm" && !review.reason?.trim()) throw new ApiError(422, "A reason is required");

  const valueBefore = target.value;
  if (review.action === "correct") {
    target.value = review.value!.trim(); // original_value is never touched
    target.flags = []; // stands in for the backend re-running its checks, with no AI call
  }
  target.review_status =
    review.action === "confirm" ? "confirmed" : review.action === "correct" ? "corrected" : "rejected";
  target.review_reason = review.reason?.trim() ?? null;
  target.reviewed_by = "demo.reviewer";
  target.reviewed_at = iso(now);
  target.version += 1;
  logAudit(
    caseId,
    `field.${target.review_status}`,
    "field",
    {
      entityId: doc.id,
      before: { field: fieldName, value: valueBefore },
      after: { field: fieldName, value: target.value, review_status: target.review_status },
      reason: review.reason,
    },
    now,
  );

  refreshDocument(doc, extraction);
  return structuredClone(target);
}

/** POST .../income/analysis: queues a run. Only a case with income documents can be run (422 otherwise). */
export function runIncomeMock(caseId: string, now: number = Date.now()): Job {
  if (!hasIncomeSeed(caseId)) throw new ApiError(422, "This case has no income documents to analyse");
  return createJob([], now, "income_analysis", caseId);
}

/** GET .../income/analysis/latest: 404 until a run has finished. */
export function getLatestIncomeMock(caseId: string): IncomeAnalysis {
  const latest = state.incomes.get(caseId);
  if (!latest) throw new ApiError(404, "No income analysis yet. Run it first.");
  return structuredClone(latest);
}

/**
 * PATCH .../income/analysis/components/{id}: include or exclude one component, reason required (422).
 * The latest analysis is replaced by the recalculated one and returned, so the screen updates at once.
 */
export function setIncomeComponentMock(
  caseId: string,
  componentId: string,
  decision: IncomeDecision,
  now: number = Date.now(),
): IncomeAnalysis {
  const latest = state.incomes.get(caseId);
  if (!latest) throw new ApiError(404, "No income analysis yet. Run it first.");
  const updated = applyIncomeDecision(latest, componentId, decision, "demo.reviewer", iso(now));
  state.incomes.set(caseId, updated);
  logAudit(caseId, decision.included ? "income.component_included" : "income.component_excluded", "income_component", { entityId: componentId, after: { included: decision.included }, reason: decision.reason }, now);
  return structuredClone(updated);
}

/** GET /guidelines/sources. */
export const listGuidelineSourcesMock = (): GuidelineSource[] => mockSources();

/** GET /guidelines/passages/{id}: 404 for an ID that names no passage. */
export const getGuidelinePassageMock = (id: string): GuidelinePassage => getMockPassage(id);

/**
 * POST /guidelines/ask: answers from the loaded sources, or says no supporting passage was found.
 * Refuses a blank question, one that is too long, or an unknown source set (422).
 */
export function askGuidelineMock(input: AskInput, now: number = Date.now()): GuidelineAnswer {
  const answer = buildGuidelineAnswer(input, newId("9"), iso(now));
  state.guidelineAnswers.set(answer.id, answer);
  return structuredClone(answer);
}

/** POST /guidelines/answers/{id}/feedback: helpful, not helpful or wrongly cited. The latest rating on an answer stands. */
export function sendGuidelineFeedbackMock(answerId: string, feedback: GuidelineFeedback): { answer_id: string; rating: FeedbackRating } {
  if (!state.guidelineAnswers.has(answerId)) throw new ApiError(404, "Answer not found");
  if (!["helpful", "not_helpful", "wrongly_cited"].includes(feedback.rating)) throw new ApiError(422, "Unknown rating");
  state.guidelineFeedback.set(answerId, { rating: feedback.rating, ...(feedback.note?.trim() ? { note: feedback.note.trim() } : {}) });
  return { answer_id: answerId, rating: feedback.rating };
}

/** What feedback has been recorded for an answer. Used by tests; the screens never read it. */
export const guidelineFeedbackMock = (answerId: string): GuidelineFeedback | undefined =>
  state.guidelineFeedback.get(answerId) ? structuredClone(state.guidelineFeedback.get(answerId)) : undefined;

/** GET .../loan-scenario: 404 until one has been entered for the case. */
export function getLoanScenarioMock(caseId: string): LoanScenario {
  const scenario = state.scenarios.get(caseId);
  if (!scenario) throw new ApiError(404, "No loan scenario has been entered for this case");
  return structuredClone(scenario);
}

/** PUT .../loan-scenario: enter the sample loan by hand, or replace it. Refused with 422 if a value is not acceptable. */
export function putLoanScenarioMock(caseId: string, input: LoanScenarioInput, now: number = Date.now()): LoanScenario {
  if (!hasAssetSeed(caseId)) throw new ApiError(404, "Case not found");
  const saved: LoanScenario = { ...checkScenario(input), updated_at: iso(now) };
  state.scenarios.set(caseId, saved);
  return structuredClone(saved);
}

/**
 * POST .../asset-liability: queues a run. It needs the loan scenario (422 without) and bank statements
 * (only Daniel's case has them). It reads the candidate income from the income analysis if one has been
 * run; if not, it uses the figure in the scenario file, so the demo works in any order.
 */
export function runAssetsMock(caseId: string, now: number = Date.now()): Job {
  if (!hasAssetSeed(caseId)) throw new ApiError(422, "This case has no bank statements to analyse");
  const scenario = state.scenarios.get(caseId);
  if (!scenario) throw new ApiError(422, "Enter the loan scenario first.");
  const income = state.incomes.get(caseId);
  const left = income?.components.find((c) => c.kind === "overtime" && !c.included);
  const { updated_at: _savedAt, ...input } = scenario;
  void _savedAt;
  const run: AssetRun = {
    scenario: input,
    candidate_monthly: income?.candidate_monthly.value ?? DEFAULT_CANDIDATE,
    overtime_monthly: income ? (left?.monthly.value ?? null) : DEFAULT_OVERTIME,
  };
  return createJob([], now, "asset_analysis", caseId, run);
}

/** GET .../asset-liability/latest: 404 until a run has finished. */
export function getLatestAssetsMock(caseId: string): AssetAnalysis {
  const latest = state.assets.get(caseId);
  if (!latest) throw new ApiError(404, "No asset analysis yet. Run it first.");
  return structuredClone(latest.analysis);
}

/** PATCH .../transactions/{id}: reclassify a line or mark a deposit as sourced, reason required (422). */
export function reviewTransactionMock(
  caseId: string,
  transactionId: string,
  review: TransactionReview,
  now: number = Date.now(),
): AssetAnalysis {
  const latest = state.assets.get(caseId);
  if (!latest) throw new ApiError(404, "No asset analysis yet. Run it first.");
  const analysis = applyTransactionReview(latest.analysis, latest.run, transactionId, review, "demo.reviewer", iso(now));
  state.assets.set(caseId, { analysis, run: latest.run });
  logAudit(
    caseId,
    review.sourced === undefined ? "assets.transaction_reclassified" : review.sourced ? "assets.deposit_sourced" : "assets.deposit_unsourced",
    "transaction",
    { entityId: transactionId, after: review.sourced === undefined ? { category: review.category } : { sourced: review.sourced }, reason: review.reason },
    now,
  );
  return structuredClone(analysis);
}

/** PATCH .../obligations/{id}: count a debt toward the DTI or leave it out, reason required (422). The ratios follow at once. */
export function reviewObligationMock(
  caseId: string,
  obligationId: string,
  review: ObligationReview,
  now: number = Date.now(),
): AssetAnalysis {
  const latest = state.assets.get(caseId);
  if (!latest) throw new ApiError(404, "No asset analysis yet. Run it first.");
  const analysis = applyObligationReview(latest.analysis, latest.run, obligationId, review, "demo.reviewer", iso(now));
  state.assets.set(caseId, { analysis, run: latest.run });
  logAudit(
    caseId,
    review.counts_toward_dti ? "assets.obligation_included" : "assets.obligation_excluded",
    "obligation",
    { entityId: obligationId, after: { counts_toward_dti: review.counts_toward_dti }, reason: review.reason },
    now,
  );
  return structuredClone(analysis);
}

/** POST .../hardship-assessment: queues a run. Only a case with a hardship letter can be run (422 otherwise). */
export function runHardshipMock(caseId: string, now: number = Date.now()): Job {
  if (!hasHardshipSeed(caseId)) throw new ApiError(422, "This case has no hardship letter to read");
  return createJob([], now, "hardship_assessment", caseId);
}

/** GET .../hardship-assessment/latest: 404 until a run has finished. */
export function getLatestHardshipMock(caseId: string): HardshipAssessment {
  const latest = state.hardship.get(caseId);
  if (!latest) throw new ApiError(404, "No hardship assessment yet. Run it first.");
  return structuredClone(latest);
}

/** PUT .../confirmations: confirm or correct one profile item. Returns the whole updated assessment. */
export function confirmProfileItemMock(
  caseId: string,
  confirmation: ProfileConfirmation,
  now: number = Date.now(),
): HardshipAssessment {
  const latest = state.hardship.get(caseId);
  if (!latest) throw new ApiError(404, "No hardship assessment yet. Run it first.");
  const updated = applyConfirmation(latest, confirmation, "demo.reviewer", iso(now));
  state.hardship.set(caseId, updated);
  logAudit(
    caseId,
    "hardship.confirmed",
    "hardship_profile",
    { after: { [confirmation.key]: confirmation.action === "correct" ? `corrected to ${confirmation.value ?? ""}` : "confirmed" }, reason: confirmation.reason },
    now,
  );
  // As the backend does: the last confirmation carries a paused pipeline pass on.
  const paused = state.pipelines.get(caseId);
  if (paused?.half === "to_pause" && !paused.noLetter && allConfirmed(caseId) && getJobMock(paused.jobId, now).status === "succeeded") {
    return { ...structuredClone(updated), resumed_job: startPipelineMock(caseId, now) };
  }
  return structuredClone(updated);
}

/** PATCH .../budget-items/{item}: adjust one expense, reason required (422). Returns the recalculated assessment. */
export function adjustBudgetItemMock(
  caseId: string,
  itemId: string,
  request: BudgetAdjustmentRequest,
  now: number = Date.now(),
): HardshipAssessment {
  const latest = state.hardship.get(caseId);
  if (!latest) throw new ApiError(404, "No hardship assessment yet. Run it first.");
  const updated = applyBudgetAdjustment(latest, itemId, request, "demo.reviewer", iso(now));
  state.hardship.set(caseId, updated);
  logAudit(
    caseId,
    request.amount === null ? "budget.adjustment_cleared" : "budget.line_adjusted",
    "budget_line",
    { entityId: itemId, after: { amount: request.amount } , reason: request.reason },
    now,
  );
  return structuredClone(updated);
}

/** POST .../completeness: runs the checklist at once (the contract answers 200 with the result, no job). */
export function runCompletenessMock(caseId: string, checklistId: string, now: number = Date.now()): ChecklistResult {
  const result = buildCompleteness(caseId, checklistId, iso(now), newId("c"));
  state.completeness.set(caseId, result);
  return structuredClone(result);
}

/** GET .../completeness/latest: 404 until the checklist has been run for the case. */
export function getLatestCompletenessMock(caseId: string): ChecklistResult {
  const latest = state.completeness.get(caseId);
  if (!latest) throw new ApiError(404, "No completeness result yet. Run the checklist first.");
  return structuredClone(latest);
}

/**
 * PATCH .../completeness/items/{item_id}: a person overrides an item, reason required (422).
 * The latest result is replaced by the recalculated one and returned.
 */
export function overrideCompletenessItemMock(
  caseId: string,
  itemId: string,
  reason: string,
  now: number = Date.now(),
): ChecklistResult {
  const latest = state.completeness.get(caseId);
  if (!latest) throw new ApiError(404, "No completeness result yet. Run the checklist first.");
  const updated = applyOverride(latest, itemId, reason, "demo.reviewer", iso(now));
  state.completeness.set(caseId, updated);
  logAudit(caseId, "completeness.item_overridden", "completeness_item", { entityId: itemId, reason }, now);
  return structuredClone(updated);
}

export function pageImageUrlMock(documentId: string, page: number): string | undefined {
  const listed = MOCK_PAGE_IMAGES[documentId]?.[page];
  if (listed) return listed;
  // An uploaded pay stub shows the mock pay stub page, matching the reading it was given.
  const doc = state.documents.find((d) => d.id === documentId);
  return doc?.doc_type === "pay_stub" && page === 1 ? MOCK_PAGE_IMAGES[PAYSTUB_DOC_ID][1] : undefined;
}

// ---- The agent screens: Underwriting copilot and Loss Mitigation recommendation ---------------------

const copilotKey = (kind: CopilotKind, caseId: string): string => `${kind}:${caseId}`;

function copilotRun(kind: CopilotKind, caseId: string): CopilotRun {
  const run = state.copilot.get(copilotKey(kind, caseId));
  if (!run) throw new ApiError(404, "No run yet. Start the agents first.");
  return run;
}

/** POST .../underwriting-report or .../lm-recommendation: starts the three agents. A new run replaces the earlier one. */
export function runCopilotMock(kind: CopilotKind, caseId: string, now: number = Date.now()): void {
  const key = copilotKey(kind, caseId);
  state.copilot.set(key, startRun(kind, caseId, now, !state.copilotRan.has(key)));
  state.copilotRan.add(key);
}

/** GET .../underwriting-report/latest: the agents' progress, and the report once they are done. 404 before the first run. */
export function getLatestUnderwritingMock(caseId: string, now: number = Date.now()): UnderwritingReport {
  return underwritingAt(copilotRun("underwriting", caseId), now);
}

/** GET .../lm-recommendation/latest: the waterfall and the lender view at once, the report when the agents are done. */
export function getLatestLmMock(caseId: string, now: number = Date.now()): LmRecommendation {
  return recommendationAt(copilotRun("lm", caseId), now);
}

/** POST .../latest/agents/{agent}/rerun: runs one agent again, alone. */
export function rerunCopilotAgentMock(kind: CopilotKind, caseId: string, agent: string, now: number = Date.now()): void {
  rerunAgent(copilotRun(kind, caseId), agent, now);
}

/** PATCH .../latest/conditions/{id}: accept, edit or reject. Returns the report as it stands. */
export function decideConditionMock(caseId: string, id: string, req: ConditionDecisionRequest, now: number = Date.now()): UnderwritingReport {
  const run = copilotRun("underwriting", caseId);
  const before = run.conditions.find((c) => c.id === id)?.decision;
  decideCondition(run, id, req, now);
  logAudit(
    caseId,
    `underwriting.condition_${req.decision}`,
    "condition",
    { entityId: id, before: { decision: before }, after: { decision: req.decision, edited_text: req.edited_text ?? null }, reason: req.reason },
    now,
  );
  return underwritingAt(run, now);
}

/** POST .../latest/conditions: the reviewer's own condition. */
export function addConditionMock(caseId: string, req: ConditionAddRequest, now: number = Date.now()): UnderwritingReport {
  const run = copilotRun("underwriting", caseId);
  addCondition(run, req, now);
  logAudit(caseId, "underwriting.condition_added", "condition", { after: { text: req.text.trim(), priority: req.priority } }, now);
  return underwritingAt(run, now);
}

/** PUT .../latest/conditions/{id}/override: the statuses are recomputed. Returns the recommendation as it stands. */
export function returnReviewMock(caseId: string, reason: string, now: number = Date.now()): LmRecommendation {
  const run = copilotRun("lm", caseId);
  returnReview(run, reason, now);
  return recommendationAt(run, now);
}

export function overrideConditionMock(caseId: string, id: string, req: OverrideRequest, now: number = Date.now()): LmRecommendation {
  const run = copilotRun("lm", caseId);
  overrideCondition(run, id, req, now);
  logAudit(caseId, "lm.condition_overridden", "waterfall_condition", { entityId: id, after: { condition: id, status: req.status }, reason: req.reason }, now);
  return recommendationAt(run, now);
}

/** POST .../lm-recommendation/latest/annotations: a note on one part of the report. Returns the recommendation as it stands. */
export function addAnnotationMock(caseId: string, req: AnnotationRequest, now: number = Date.now()): LmRecommendation {
  const run = copilotRun("lm", caseId);
  addAnnotation(run, req, now);
  logAudit(caseId, "lm.annotation_added", "annotation", { after: { section: req.section, text: req.text.trim() } }, now);
  return recommendationAt(run, now);
}

/** POST .../latest/sign-off: records that a person reviewed this version. It is not a decision. */
export function signOffMock(kind: CopilotKind, caseId: string, note?: string, now: number = Date.now()): SignOffResult {
  const result = signOff(copilotRun(kind, caseId), note, now);
  logAudit(
    caseId,
    "report.signed_off",
    "report",
    {
      before: { report_status: "in_review" },
      after: { report_status: "signed_off", report_version: result.sign_off.report_version, kind, statement: result.sign_off.statement },
      reason: note,
    },
    now,
  );
  return result;
}
