// Thin API layer. Screens call these functions and never fetch directly, so the swap from mocks
// to the real FastAPI backend (contracts/openapi.yaml) is a flag, not a rewrite.
import { mockCases } from "@/mocks/data";
import { mockSettings } from "@/mocks/settings";
import {
  addAnnotationMock,
  addConditionMock,
  adjustBudgetItemMock,
  decideConditionMock,
  confirmProfileItemMock,
  getExtractionMock,
  getJobMock,
  getLatestCompletenessMock,
  getLatestHardshipMock,
  askGuidelineMock,
  getGuidelinePassageMock,
  getLatestAssetsMock,
  getLatestIncomeMock,
  getLatestLmMock,
  getLatestUnderwritingMock,
  getComplianceClockMock,
  getIntakeMock,
  markTimingDealtWithMock,
  overrideTimingHoldMock,
  getPipelineMock,
  recordCaseEventMock,
  listPipelineEventsMock,
  startPipelineMock,
  createDraftMock,
  editDraftSectionMock,
  getDraftMock,
  listDraftsMock,
  regenerateDraftSectionMock,
  releaseDraftMock,
  reviewDraftMock,
  getLoanScenarioMock,
  listAuditMock,
  listDocumentsMock,
  listGuidelineSourcesMock,
  overrideCompletenessItemMock,
  overrideConditionMock,
  returnReviewMock,
  pageImageUrlMock,
  putLoanScenarioMock,
  reviewFieldMock,
  reviewObligationMock,
  rerunCopilotAgentMock,
  reviewTransactionMock,
  runAssetsMock,
  runCompletenessMock,
  runCopilotMock,
  runHardshipMock,
  runIncomeMock,
  sendGuidelineFeedbackMock,
  setDocumentTypeMock,
  setIncomeComponentMock,
  signOffMock,
  uploadMock,
} from "@/mocks/store";
import { ApiError } from "./api-error";
import {
  obligationRequest,
  scenarioRequest,
  toAssetAnalysis,
  toLoanScenario,
  transactionRequest,
  type RealAssetAnalysis,
  type RealLoanScenario,
} from "./assets-real";
import type {
  AssetAnalysis,
  LoanScenario,
  LoanScenarioInput,
  ObligationReview,
  TransactionReview,
} from "./assets-types";
import { auditQueryString, toAuditPage, type RealAuditPage } from "./audit-real";
import type { AuditPage, AuditQuery } from "./audit-types";
import type { ChecklistResult } from "./completeness";
import type {
  AgentName,
  AnnotationRequest,
  ConditionAddRequest,
  ConditionDecisionRequest,
  LmRecommendation,
  OverrideRequest,
  SignOffResult,
  UnderwritingReport,
} from "./copilot-types";
import {
  addBody,
  decisionBody,
  overrideBody,
  toLmRecommendation,
  toSignOffResult,
  toUnderwritingReport,
  type RealLmRecommendation,
  type RealReportBundle,
  type RealSignOffResult,
} from "./copilot-real";
import { cleanReason } from "./documents";
import { toComplianceClock, type RealComplianceClock } from "./clock-real";
import type { ComplianceClock, HoldOverrideRequest } from "./clock-types";
import { toIntake, type RealIntake } from "./intake-real";
import type { CaseEventRequest, Intake } from "./intake-types";
import { toPipeline, type RealPipeline } from "./pipeline-real";
import { toDraft, toDraftRelease, type RealDraft, type RealDraftRelease } from "./drafts-real";
import type { Draft, DraftAccepted, DraftList, DraftRelease, DraftType } from "./drafts-types";
import type { Pipeline, PipelineEventPage } from "./pipeline-types";
import { toSettings, type RealSettings } from "./settings-real";
import type { Settings } from "./settings-types";
import { componentRequest, toIncomeAnalysis, type RealIncomeAnalysis } from "./income-real";
import { toGuidelinePassage, toGuidelineSource, type RealPassage, type RealSource } from "./guidelines-real";
import { routedBody, routedPath } from "./model-routing";
import type { FeedbackRating, GuidelineAnswer, GuidelinePassage, GuidelineSource, SourceSet } from "./guidelines-types";
import type { BudgetAdjustmentRequest, HardshipAssessment, ProfileConfirmation } from "./hardship-types";
import {
  adjustmentRequest,
  confirmationRequest,
  type RealHardshipAssessment,
  toHardshipAssessment,
} from "./hardship-real";
import type { IncomeAnalysis, IncomeDecision } from "./income-types";
import type {
  Case,
  DocumentSummary,
  DocumentType,
  Extraction,
  Field,
  FieldReview,
  Job,
  Pillar,
} from "./types";

export const USE_MOCKS = process.env.NEXT_PUBLIC_USE_MOCKS === "true";
const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

/**
 * Where a call goes. In the browser it goes to this app's own `/api/proxy`, which adds the access token
 * from an httpOnly cookie and forwards it to the backend (see lib/proxy.ts), so no token is ever in a
 * script and no cross-site call is made. On the Next server it goes straight to the backend.
 */
const baseUrl = () => (typeof window === "undefined" ? API_URL : "/api/proxy");

/** What happens when the backend refuses the token. A separate object so a test can replace it. */
export const sessionEnded = {
  redirect: () => window.location.assign("/login?expired=1"),
};

async function rawRequest(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(`${baseUrl()}${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    // The token ended or was refused: go to the sign-in page, which says the session ended.
    if (res.status === 401 && typeof window !== "undefined") sessionEnded.redirect();
    let message = `API ${res.status} on ${path}`;
    let code: string | undefined;
    try {
      const body = (await res.json()) as { code?: string; message?: string };
      if (body.message) message = body.message;
      code = body.code;
    } catch {
      // keep the default message
    }
    throw new ApiError(res.status, message, code);
  }
  return res;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await rawRequest(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  return (await res.json()) as T;
}

export async function listCases(pillar?: Pillar): Promise<Case[]> {
  if (USE_MOCKS) {
    return mockCases.filter((c) => !pillar || c.pillar === pillar);
  }
  const qs = pillar ? `?pillar=${pillar}` : "";
  const data = await request<{ items: Case[] }>(`/cases${qs}`);
  return data.items;
}

export async function listDocuments(
  caseId: string,
  options: { needsReview?: boolean } = {},
): Promise<DocumentSummary[]> {
  if (USE_MOCKS) {
    return listDocumentsMock(caseId, options.needsReview);
  }
  const qs = options.needsReview ? "?needs_review=true" : "";
  const data = await request<{ items: DocumentSummary[] }>(`/cases/${caseId}/documents${qs}`);
  return data.items;
}

/** POST /cases/{id}/documents (multipart). Returns the new documents and the processing job. */
export async function uploadDocuments(
  caseId: string,
  files: File[],
  declaredType: DocumentType | "auto" = "auto",
): Promise<{ documents: DocumentSummary[]; job: Job }> {
  if (USE_MOCKS) {
    return uploadMock(
      caseId,
      files.map((f) => f.name),
      declaredType,
    );
  }
  const body = new FormData();
  for (const f of files) body.append("files", f);
  body.append("declared_type", declaredType);
  // No Content-Type header: the browser sets the multipart boundary itself.
  const res = await rawRequest(`/cases/${caseId}/documents`, { method: "POST", body });
  return (await res.json()) as { documents: DocumentSummary[]; job: Job };
}

/** GET /jobs/{id}. Poll until status is "succeeded" or "failed". */
export async function getJob(jobId: string): Promise<Job> {
  if (USE_MOCKS) return getJobMock(jobId);
  return request<Job>(`/jobs/${jobId}`);
}

/** GET .../extraction: fields (flagged first), document flags and summary. */
export async function getExtraction(caseId: string, documentId: string): Promise<Extraction> {
  if (USE_MOCKS) return getExtractionMock(caseId, documentId);
  return request<Extraction>(`/cases/${caseId}/documents/${documentId}/extraction`);
}

/**
 * PATCH .../fields/{name}: confirm, correct or reject. The original value is always kept by the
 * server. Throws ApiError 409 when `expected_version` is stale and 422 when a reason is missing.
 */
export async function reviewField(
  caseId: string,
  documentId: string,
  fieldName: string,
  review: FieldReview,
): Promise<Field> {
  if (USE_MOCKS) return reviewFieldMock(caseId, documentId, fieldName, review);
  return request<Field>(`/cases/${caseId}/documents/${documentId}/fields/${fieldName}`, {
    method: "PATCH",
    body: JSON.stringify(review),
  });
}

/** PUT .../type: 200 when the type was only confirmed, 202 with a job when extraction is re-queued. */
export async function setDocumentType(
  caseId: string,
  documentId: string,
  docType: DocumentType,
  reason?: string,
): Promise<{ document: DocumentSummary; job?: Job }> {
  const cleaned = cleanReason(reason);
  if (USE_MOCKS) return setDocumentTypeMock(caseId, documentId, docType, cleaned);
  const res = await rawRequest(`/cases/${caseId}/documents/${documentId}/type`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ doc_type: docType, ...(cleaned ? { reason: cleaned } : {}) }),
  });
  const data = (await res.json()) as DocumentSummary | { document: DocumentSummary; job: Job };
  return "document" in data ? data : { document: data };
}

/**
 * POST /cases/{id}/income-analysis: queues a run and returns its job to poll with getJob. Not in
 * contracts/openapi.yaml yet (TODO F2 Income); the backend on `main` serves it, and answers
 * `{ job, analysis_id }`, so the job is taken out of it. Throws ApiError 422 when the case has no income documents.
 */
export async function runIncomeAnalysis(caseId: string): Promise<Job> {
  if (USE_MOCKS) return runIncomeMock(caseId);
  return (await request<{ job: Job }>(`/cases/${caseId}/income-analysis`, { method: "POST" })).job;
}

/**
 * GET /cases/{id}/income-analysis/latest. Throws ApiError 404 before the first run. The real answer has
 * its own shape (see income-real.ts), which is translated here so the screen sees one shape in both modes.
 */
export async function getLatestIncome(caseId: string): Promise<IncomeAnalysis> {
  if (USE_MOCKS) return getLatestIncomeMock(caseId);
  return toIncomeAnalysis(await request<RealIncomeAnalysis>(`/cases/${caseId}/income-analysis/latest`), caseId);
}

/**
 * PATCH /cases/{id}/income-analysis/latest/components/{component_id}: include or exclude one component.
 * Returns the whole recalculated analysis, so the screen replaces what it shows. The reason is required
 * (ApiError 422 without it). Answers 409 with code `stale_analysis` when a newer analysis has replaced
 * the one on screen.
 */
export async function setIncomeComponent(
  caseId: string,
  componentId: string,
  decision: IncomeDecision,
): Promise<IncomeAnalysis> {
  const clean = { included: decision.included, reason: decision.reason.trim() };
  if (USE_MOCKS) return setIncomeComponentMock(caseId, componentId, clean);
  return toIncomeAnalysis(
    await request<RealIncomeAnalysis>(`/cases/${caseId}/income-analysis/latest/components/${componentId}`, {
      method: "PATCH",
      body: JSON.stringify(componentRequest(clean)),
    }),
    caseId,
  );
}

/**
 * POST /cases/{id}/completeness: runs the checklist and returns the result at once (no job). In the
 * contract. Throws ApiError 422 for an unknown checklist.
 */
export async function runCompleteness(caseId: string, checklistId: string): Promise<ChecklistResult> {
  if (USE_MOCKS) return runCompletenessMock(caseId, checklistId);
  return request<ChecklistResult>(`/cases/${caseId}/completeness`, {
    method: "POST",
    body: JSON.stringify({ checklist_id: checklistId }),
  });
}

/** GET /cases/{id}/completeness/latest. In the contract. Throws ApiError 404 before the first run. */
export async function getLatestCompleteness(caseId: string): Promise<ChecklistResult> {
  if (USE_MOCKS) return getLatestCompletenessMock(caseId);
  return request<ChecklistResult>(`/cases/${caseId}/completeness/latest`);
}

/**
 * PATCH /cases/{id}/completeness/latest/items/{item_id}: override one item with a written reason, which
 * counts it as satisfied. The body is `{ action: "override", reason }` (the backend also takes
 * `action: "clear"`, which the screen does not use yet). Returns the whole recalculated result, in the
 * contract's shape. Not in the contract yet (docs/contract-proposal-d4.md has the YAML). The reason is
 * required (ApiError 422 without it); 409 with code `already_overridden` or `nothing_to_override`.
 * The real item carries no `overridden_by`, `overridden_at` or `original_status`, and the screen copes.
 */
export async function overrideCompletenessItem(
  caseId: string,
  itemId: string,
  reason: string,
): Promise<ChecklistResult> {
  const cleaned = reason.trim();
  if (USE_MOCKS) return overrideCompletenessItemMock(caseId, itemId, cleaned);
  return request<ChecklistResult>(`/cases/${caseId}/completeness/latest/items/${itemId}`, {
    method: "PATCH",
    body: JSON.stringify({ action: "override", reason: cleaned }),
  });
}

/**
 * POST /cases/{id}/hardship-assessment: queues a run (the letter is read by one AI call) and returns
 * its job to poll with getJob. Path from Feature Design 7.8; not in contracts/openapi.yaml yet. The real
 * backend answers `{ job }` (backend/app/api/routers/hardship.py), so the job is taken out of it.
 * Throws ApiError 409 when the case has no hardship letter.
 */
export async function runHardshipAssessment(caseId: string): Promise<Job> {
  if (USE_MOCKS) return runHardshipMock(caseId);
  return (await request<{ job: Job }>(`/cases/${caseId}/hardship-assessment`, { method: "POST" })).job;
}

/**
 * GET /cases/{id}/hardship-assessment/latest: profile, checks, budget and measures. 404 before the
 * first run. The real answer has its own shape (see hardship-real.ts), which is translated here so the
 * screen sees one shape in both modes.
 */
export async function getLatestHardship(caseId: string): Promise<HardshipAssessment> {
  if (USE_MOCKS) return getLatestHardshipMock(caseId);
  return toHardshipAssessment(
    await request<RealHardshipAssessment>(`/cases/${caseId}/hardship-assessment/latest`),
    caseId,
  );
}

/**
 * PUT /cases/{id}/hardship-assessment/latest/confirmations: confirm what the letter reading said for
 * one profile item, or correct it (a correction needs a value and a reason, ApiError 422 without
 * them). The original reading is kept. Returns the whole updated assessment. Same proposal as above.
 */
export async function confirmProfileItem(
  caseId: string,
  confirmation: ProfileConfirmation,
): Promise<HardshipAssessment> {
  const clean: ProfileConfirmation = {
    key: confirmation.key,
    action: confirmation.action,
    ...(confirmation.value?.trim() ? { value: confirmation.value.trim() } : {}),
    ...(confirmation.reason?.trim() ? { reason: confirmation.reason.trim() } : {}),
  };
  if (USE_MOCKS) return confirmProfileItemMock(caseId, clean);
  // The real body names the item: { duration: { value, reason } }, or { duration: {} } to confirm it.
  return toHardshipAssessment(
    await request<RealHardshipAssessment>(`/cases/${caseId}/hardship-assessment/latest/confirmations`, {
      method: "PUT",
      body: JSON.stringify(confirmationRequest(clean)),
    }),
    caseId,
  );
}

/**
 * PATCH /cases/{id}/hardship-assessment/latest/budget/{line_id}: set how much of an expense counts
 * each month, with a required reason (ApiError 422 without one), or clears an earlier adjustment when the
 * amount is null. Never calls the AI. Returns the whole
 * recalculated assessment, so every measure updates at once. The mock keeps the earlier proposed path
 * (`budget-items`); the real backend's path and body (`adjusted_amount`) are used in real mode.
 */
export async function adjustBudgetItem(
  caseId: string,
  itemId: string,
  adjustment: BudgetAdjustmentRequest,
): Promise<HardshipAssessment> {
  const clean = { amount: adjustment.amount === null ? null : adjustment.amount.trim(), reason: adjustment.reason.trim() };
  if (USE_MOCKS) return adjustBudgetItemMock(caseId, itemId, clean);
  return toHardshipAssessment(
    await request<RealHardshipAssessment>(`/cases/${caseId}/hardship-assessment/latest/budget/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify(adjustmentRequest(clean)),
    }),
    caseId,
  );
}

/**
 * GET /cases/{id}/loan-scenario: the sample loan entered for a case. Throws ApiError 404 when none has
 * been entered. Not in contracts/openapi.yaml yet (Feature Design 3.7); the real answer is translated.
 */
export async function getLoanScenario(caseId: string): Promise<LoanScenario> {
  if (USE_MOCKS) return getLoanScenarioMock(caseId);
  return toLoanScenario(await request<RealLoanScenario>(`/cases/${caseId}/loan-scenario`));
}

/**
 * PUT /cases/{id}/loan-scenario: enter the sample loan by hand, or replace it. Amounts are text. Throws
 * ApiError 422 when a value is not acceptable (a property value of zero, an amount with three decimals).
 */
export async function putLoanScenario(caseId: string, input: LoanScenarioInput): Promise<LoanScenario> {
  const clean = scenarioRequest({
    purpose: input.purpose.trim(),
    occupancy: input.occupancy.trim(),
    property_value: input.property_value.trim(),
    loan_amount: input.loan_amount.trim(),
    proposed_housing_payment: input.proposed_housing_payment.trim(),
    funds_to_close: input.funds_to_close.trim(),
  });
  if (USE_MOCKS) return putLoanScenarioMock(caseId, clean);
  return toLoanScenario(
    await request<RealLoanScenario>(`/cases/${caseId}/loan-scenario`, { method: "PUT", body: JSON.stringify(clean) }),
  );
}

/**
 * POST /cases/{id}/asset-liability: queues a run and returns its job to poll with getJob. The real
 * backend answers `{ job, analysis_id }`, so the job is taken out of it. Needs the loan scenario first.
 */
export async function runAssetAnalysis(caseId: string): Promise<Job> {
  if (USE_MOCKS) return runAssetsMock(caseId);
  return (await request<{ job: Job }>(`/cases/${caseId}/asset-liability`, { method: "POST" })).job;
}

/** GET /cases/{id}/asset-liability/latest. Throws ApiError 404 before the first run. */
export async function getLatestAssetAnalysis(caseId: string): Promise<AssetAnalysis> {
  if (USE_MOCKS) return getLatestAssetsMock(caseId);
  return toAssetAnalysis(await request<RealAssetAnalysis>(`/cases/${caseId}/asset-liability/latest`), caseId);
}

/**
 * PATCH /cases/{id}/asset-liability/latest/transactions/{id}: give a line another category, or mark a
 * deposit as sourced, with a required reason (ApiError 422 without one). Returns the whole recalculated
 * analysis, so every figure updates at once. What the system chose is kept beside the change.
 */
export async function reviewTransaction(
  caseId: string,
  transactionId: string,
  review: TransactionReview,
): Promise<AssetAnalysis> {
  const clean: TransactionReview = { ...review, reason: review.reason.trim() };
  if (USE_MOCKS) return reviewTransactionMock(caseId, transactionId, clean);
  return toAssetAnalysis(
    await request<RealAssetAnalysis>(`/cases/${caseId}/asset-liability/latest/transactions/${transactionId}`, {
      method: "PATCH",
      body: JSON.stringify(transactionRequest(clean)),
    }),
    caseId,
  );
}

/**
 * PATCH /cases/{id}/asset-liability/latest/obligations/{id}: count a debt toward the DTI or leave it
 * out, with a required reason. Returns the whole recalculated analysis; the ratios update at once.
 */
export async function reviewObligation(
  caseId: string,
  obligationId: string,
  review: ObligationReview,
): Promise<AssetAnalysis> {
  const clean = obligationRequest({ counts_toward_dti: review.counts_toward_dti, reason: review.reason.trim() });
  if (USE_MOCKS) return reviewObligationMock(caseId, obligationId, clean);
  return toAssetAnalysis(
    await request<RealAssetAnalysis>(`/cases/${caseId}/asset-liability/latest/obligations/${obligationId}`, {
      method: "PATCH",
      body: JSON.stringify(clean),
    }),
    caseId,
  );
}

/** GET /guidelines/sources: the loaded sources with their labels. On `main` (read only). */
export async function listGuidelineSources(): Promise<GuidelineSource[]> {
  if (USE_MOCKS) return listGuidelineSourcesMock();
  return (await request<{ items: RealSource[] }>("/guidelines/sources")).items.map(toGuidelineSource);
}

/** GET /guidelines/passages/{id}: one passage by the ID an answer or a finding cites. Throws ApiError 404 for an unknown ID. */
export async function getGuidelinePassage(passageId: string): Promise<GuidelinePassage> {
  if (USE_MOCKS) return getGuidelinePassageMock(passageId);
  return toGuidelinePassage(await request<RealPassage>(`/guidelines/passages/${encodeURIComponent(passageId)}`));
}

/**
 * POST /guidelines/ask: a question, the source set and, optionally, a case whose facts are attached.
 * Answers with the cited answer at once (no job). The endpoint is Arindam's and is not on `main` yet,
 * so the answer's shape is our proposal (see guidelines-types.ts), and a real backend without it
 * answers 404 or 405, which is turned into a plain message.
 */
export async function askGuideline(question: string, sourceSet: SourceSet, caseId: string | null): Promise<GuidelineAnswer> {
  const clean = { question: question.trim(), source_set: sourceSet, case_id: caseId };
  if (USE_MOCKS) return askGuidelineMock(clean);
  try {
    return await request<GuidelineAnswer>("/guidelines/ask", { method: "POST", body: JSON.stringify(routedBody(clean)) });
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
      throw new ApiError(e.status, "The guideline assistant is not available on this backend yet: the question endpoint is still to come.");
    }
    throw e;
  }
}

/**
 * POST /guidelines/answers/{id}/feedback: helpful, not helpful or wrongly cited, with an optional note.
 * Proposal, not on `main`. Throws ApiError 404 for an unknown answer.
 */
export async function sendGuidelineFeedback(answerId: string, rating: FeedbackRating, note?: string): Promise<void> {
  const body = { rating, ...(note?.trim() ? { note: note.trim() } : {}) };
  if (USE_MOCKS) {
    sendGuidelineFeedbackMock(answerId, body);
    return;
  }
  await request<unknown>(`/guidelines/answers/${encodeURIComponent(answerId)}/feedback`, { method: "POST", body: JSON.stringify(body) });
}

// ---- Underwriting agent and Loss Mitigation recommendation (Feature Design 6 and 8) ---------------------
//
// On `main` (backend/app/api/routers/underwriting.py and lm_recommendation.py), not yet in the contract:
// reading the latest, deciding or adding a condition, overriding a waterfall condition, and signing off.
// Starting a run and re-running one agent are Arindam's and are NOT on `main`, so a real backend without
// them answers 404 or 405, which is turned into a plain message. Statuses and sections are translated in
// copilot-real.ts.

/** The job a start or re-run answered with ({"job": {"id": ...}}), or null when the backend names none. */
const jobIdOf = (accepted: unknown): string | null => {
  const id = (accepted as { job?: { id?: unknown } } | null)?.job?.id;
  return typeof id === "string" && id ? id : null;
};

const agentsNotReady = (e: unknown, what: string): never => {
  if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
    throw new ApiError(e.status, `${what} is not available on this backend yet: the agents are still to come.`);
  }
  throw e;
};

/** POST /cases/{id}/underwriting-report: starts the agents. Answers with the job to follow (GET /jobs/{id}), or null when the backend names none. */
export async function runUnderwritingReport(caseId: string): Promise<string | null> {
  if (USE_MOCKS) {
    runCopilotMock("underwriting", caseId);
    return null;
  }
  try {
    return jobIdOf(await request<unknown>(routedPath(`/cases/${caseId}/underwriting-report`), { method: "POST" }));
  } catch (e) {
    return agentsNotReady(e, "Starting the underwriting agent");
  }
}

/** GET /cases/{id}/underwriting-report/latest. Throws ApiError 404 before the first run. */
export async function getLatestUnderwritingReport(caseId: string): Promise<UnderwritingReport> {
  if (USE_MOCKS) return getLatestUnderwritingMock(caseId);
  return toUnderwritingReport(await request<RealReportBundle>(`/cases/${caseId}/underwriting-report/latest`));
}

/** POST .../underwriting-report/latest/agents/{agent}/rerun: runs one agent again, alone. */
export async function rerunUnderwritingAgent(caseId: string, agent: AgentName): Promise<string | null> {
  if (USE_MOCKS) {
    rerunCopilotAgentMock("underwriting", caseId, agent);
    return null;
  }
  try {
    return jobIdOf(await request<unknown>(routedPath(`/cases/${caseId}/underwriting-report/latest/agents/${agent}/rerun`), { method: "POST" }));
  } catch (e) {
    return agentsNotReady(e, "Re-running an agent");
  }
}

/**
 * PATCH .../underwriting-report/latest/conditions/{id}: accept, edit or reject a suggested condition. An edit
 * needs the new text and a reason, a rejection needs a reason (422 otherwise). The agents' own text is kept
 * beside the edit. Answers with the report as it now stands.
 */
export async function decideUnderwritingCondition(
  caseId: string,
  conditionId: string,
  req: ConditionDecisionRequest,
): Promise<UnderwritingReport> {
  const body = decisionBody(req);
  if (USE_MOCKS) return decideConditionMock(caseId, conditionId, body);
  return toUnderwritingReport(
    await request<RealReportBundle>(`/cases/${caseId}/underwriting-report/latest/conditions/${encodeURIComponent(conditionId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  );
}

/** POST .../underwriting-report/latest/conditions: the reviewer's own condition. Answers with the report as it now stands. */
export async function addUnderwritingCondition(caseId: string, req: ConditionAddRequest): Promise<UnderwritingReport> {
  const body = addBody(req);
  if (USE_MOCKS) return addConditionMock(caseId, body);
  return toUnderwritingReport(
    await request<RealReportBundle>(`/cases/${caseId}/underwriting-report/latest/conditions`, { method: "POST", body: JSON.stringify(body) }),
  );
}

/** POST .../underwriting-report/latest/sign-off: records that a person reviewed this version. It is not a decision. */
export async function signOffUnderwriting(caseId: string, note?: string): Promise<SignOffResult> {
  const body = note?.trim() ? { note: note.trim() } : {};
  if (USE_MOCKS) return signOffMock("underwriting", caseId, note);
  return toSignOffResult(
    await request<RealSignOffResult>(`/cases/${caseId}/underwriting-report/latest/sign-off`, { method: "POST", body: JSON.stringify(body) }),
  );
}

/** POST /cases/{id}/lm-recommendation: applies the investor's rules at once and starts the three agents. */
export async function runLmRecommendation(caseId: string): Promise<string | null> {
  if (USE_MOCKS) {
    runCopilotMock("lm", caseId);
    return null;
  }
  try {
    return jobIdOf(await request<unknown>(routedPath(`/cases/${caseId}/lm-recommendation`), { method: "POST" }));
  } catch (e) {
    return agentsNotReady(e, "Starting the recommendation");
  }
}

/** GET /cases/{id}/lm-recommendation/latest: the waterfall and lender view, and the report once the agents are done. 404 before the first run. */
export async function getLatestLmRecommendation(caseId: string): Promise<LmRecommendation> {
  if (USE_MOCKS) return getLatestLmMock(caseId);
  return toLmRecommendation(await request<RealLmRecommendation>(`/cases/${caseId}/lm-recommendation/latest`));
}

/** POST .../lm-recommendation/latest/agents/{agent}/rerun: runs one agent again, alone. */
export async function rerunLmAgent(caseId: string, agent: AgentName): Promise<string | null> {
  if (USE_MOCKS) {
    rerunCopilotAgentMock("lm", caseId, agent);
    return null;
  }
  try {
    return jobIdOf(await request<unknown>(routedPath(`/cases/${caseId}/lm-recommendation/latest/agents/${agent}/rerun`), { method: "POST" }));
  } catch (e) {
    return agentsNotReady(e, "Re-running an agent");
  }
}

/**
 * PUT .../lm-recommendation/latest/conditions/{id}/override: sets a condition's status, reason required (422).
 * The rules' own status is kept beside it and every option's status is recomputed by the backend. Answers
 * with the recommendation as it now stands.
 */
export async function overrideLmCondition(caseId: string, conditionId: string, req: OverrideRequest): Promise<LmRecommendation> {
  const body = overrideBody(req);
  if (USE_MOCKS) return overrideConditionMock(caseId, conditionId, body);
  return toLmRecommendation(
    await request<RealLmRecommendation>(`/cases/${caseId}/lm-recommendation/latest/conditions/${encodeURIComponent(conditionId)}/override`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  );
}

/**
 * POST .../lm-recommendation/latest/annotations: a note on one part of the report (Feature Design 8.2, step 5).
 * Notes are only added: nothing the agents wrote is changed. Answers with the recommendation as it now stands.
 */
export async function addLmAnnotation(caseId: string, req: AnnotationRequest): Promise<LmRecommendation> {
  const body: AnnotationRequest = { section: req.section, text: req.text.trim() };
  if (USE_MOCKS) return addAnnotationMock(caseId, body);
  return toLmRecommendation(
    await request<RealLmRecommendation>(`/cases/${caseId}/lm-recommendation/latest/annotations`, { method: "POST", body: JSON.stringify(body) }),
  );
}

/** POST .../lm-recommendation/latest/sign-off: records that a person reviewed this version. It is not a decision. */
export async function signOffLm(caseId: string, note?: string): Promise<SignOffResult> {
  const body = note?.trim() ? { note: note.trim() } : {};
  if (USE_MOCKS) return signOffMock("lm", caseId, note);
  return toSignOffResult(
    await request<RealSignOffResult>(`/cases/${caseId}/lm-recommendation/latest/sign-off`, { method: "POST", body: JSON.stringify(body) }),
  );
}

/** POST .../lm-recommendation/latest/return: the second reviewer sends the report back, with a reason. Not a decision. */
export async function returnLmReview(caseId: string, reason: string): Promise<LmRecommendation> {
  const body = { reason: reason.trim() };
  if (USE_MOCKS) return returnReviewMock(caseId, body.reason);
  return toLmRecommendation(
    await request<RealLmRecommendation>(`/cases/${caseId}/lm-recommendation/latest/return`, { method: "POST", body: JSON.stringify(body) }),
  );
}

/**
 * POST /cases/{id}/lm-pipeline: starts the loss mitigation pipeline, or continues it. It runs what code
 * can and stops where a person must act. A second start while one is running answers with that job.
 */
export async function startPipeline(caseId: string): Promise<Job> {
  if (USE_MOCKS) return startPipelineMock(caseId);
  return (await request<{ job: Job }>(routedPath(`/cases/${caseId}/lm-pipeline`), { method: "POST" })).job;
}

/** GET /cases/{id}/intake: the investor and loan status with their source, the rule set and the dates. */
export async function getIntake(caseId: string): Promise<Intake> {
  if (USE_MOCKS) return getIntakeMock(caseId);
  return toIntake(await request<RealIntake>(`/cases/${caseId}/intake`));
}

/** POST /cases/{id}/events: records a date, or corrects one with a reason. The earlier value stays. */
export async function recordCaseEvent(caseId: string, event: CaseEventRequest): Promise<Intake> {
  if (USE_MOCKS) return recordCaseEventMock(caseId, event);
  return toIntake(await request<RealIntake>(`/cases/${caseId}/events`, { method: "POST", body: JSON.stringify(event) }));
}

/** GET /cases/{id}/compliance-clock: the timing items, their dates, statuses and holds. */
export async function getComplianceClock(caseId: string): Promise<ComplianceClock> {
  if (USE_MOCKS) return getComplianceClockMock(caseId);
  return toComplianceClock(await request<RealComplianceClock>(`/cases/${caseId}/compliance-clock`));
}

async function actOnTimingItem(caseId: string, itemId: string, action: string, body: object): Promise<ComplianceClock> {
  const path = `/cases/${caseId}/compliance-clock/items/${itemId}/${action}`;
  return toComplianceClock(await request<RealComplianceClock>(path, { method: "POST", body: JSON.stringify(body) }));
}

/** Records, with a reason, that a person dealt with the item. It says nothing about compliance. */
export async function markTimingDealtWith(caseId: string, itemId: string, reason: string): Promise<ComplianceClock> {
  if (USE_MOCKS) return markTimingDealtWithMock(caseId, itemId, reason);
  return actOnTimingItem(caseId, itemId, "dealt-with", { reason });
}

/** Lets one held step proceed, with a reason. The override stays visible. */
export async function overrideTimingHold(caseId: string, itemId: string, override: HoldOverrideRequest): Promise<ComplianceClock> {
  if (USE_MOCKS) return overrideTimingHoldMock(caseId, itemId, override);
  return actOnTimingItem(caseId, itemId, "hold-override", override);
}

/** GET /cases/{id}/lm-pipeline: each stage's status, the next thing to do and the newest job. */
export async function getPipeline(caseId: string): Promise<Pipeline> {
  if (USE_MOCKS) return getPipelineMock(caseId);
  return toPipeline(await request<RealPipeline>(`/cases/${caseId}/lm-pipeline`));
}

/** GET /cases/{id}/lm-pipeline/events: what people, stages and agents did, newest first. */
export async function listPipelineEvents(caseId: string, cursor: string | null = null, limit = 50): Promise<PipelineEventPage> {
  if (USE_MOCKS) return listPipelineEventsMock(caseId, cursor, limit);
  const query = new URLSearchParams({ limit: String(limit), ...(cursor ? { cursor } : {}) });
  return request<PipelineEventPage>(`/cases/${caseId}/lm-pipeline/events?${query}`);
}

/**
 * POST /cases/{id}/drafts: drafts one case communication, or drafts it again as a new version. 409 while
 * it cannot be drafted yet. Nothing is sent.
 */
export async function createDraft(caseId: string, type: DraftType): Promise<DraftAccepted> {
  if (USE_MOCKS) return createDraftMock(caseId, type);
  return request<DraftAccepted>(`/cases/${caseId}/drafts`, { method: "POST", body: JSON.stringify({ type }) });
}

/** GET /cases/{id}/drafts: the case's drafts, and which types can be drafted now. */
export async function listDrafts(caseId: string): Promise<DraftList> {
  if (USE_MOCKS) return listDraftsMock(caseId);
  return request<DraftList>(`/cases/${caseId}/drafts`);
}

/** GET /cases/{id}/drafts/{draft}: the latest version, its checks and what people recorded about it. */
export async function getDraft(caseId: string, draftId: string): Promise<Draft> {
  if (USE_MOCKS) return getDraftMock(caseId, draftId);
  return toDraft(await request<RealDraft>(`/cases/${caseId}/drafts/${draftId}`));
}

/** PATCH .../sections/{section}: a person's text for one written section. A new version, checked again. */
export async function editDraftSection(caseId: string, draftId: string, sectionId: string, text: string, version: number): Promise<Draft> {
  if (USE_MOCKS) return editDraftSectionMock(caseId, draftId, sectionId, text, version);
  return toDraft(
    await request<RealDraft>(`/cases/${caseId}/drafts/${draftId}/sections/${sectionId}`, { method: "PATCH", body: JSON.stringify({ text, version }) }),
  );
}

/** POST .../sections/{section}/regenerate: has one written section drafted again. */
export async function regenerateDraftSection(caseId: string, draftId: string, sectionId: string): Promise<Job> {
  if (USE_MOCKS) return regenerateDraftSectionMock(caseId, draftId, sectionId);
  return (await request<{ job: Job }>(`/cases/${caseId}/drafts/${draftId}/sections/${sectionId}/regenerate`, { method: "POST" })).job;
}

/** POST .../review: records that you reviewed this version. It is not a decision. */
export async function reviewDraft(caseId: string, draftId: string, version: number): Promise<Draft> {
  if (USE_MOCKS) return reviewDraftMock(caseId, draftId, version);
  return toDraft(await request<RealDraft>(`/cases/${caseId}/drafts/${draftId}/review`, { method: "POST", body: JSON.stringify({ version }) }));
}

/** POST .../release: records the release of a reviewed version and returns its text to copy. Nothing is sent. */
export async function releaseDraft(caseId: string, draftId: string, version: number): Promise<DraftRelease> {
  if (USE_MOCKS) return releaseDraftMock(caseId, draftId, version);
  return toDraftRelease(
    await request<RealDraftRelease>(`/cases/${caseId}/drafts/${draftId}/release`, { method: "POST", body: JSON.stringify({ version }) }),
  );
}

/**
 * GET /cases/{id}/audit: every upload, analysis, review action and sign-off on a case, newest first (Feature
 * Design: Audit Store). On `main` (backend/app/api/routers/audit.py), not yet in the contract. Filter by exact
 * `action` or `entity_type`; page back with `before`, the id of the last event already shown.
 */
export async function listCaseAudit(caseId: string, query: AuditQuery = {}): Promise<AuditPage> {
  if (USE_MOCKS) return listAuditMock(caseId, query);
  return toAuditPage(await request<RealAuditPage>(`/cases/${caseId}/audit${auditQueryString(query)}`));
}

/**
 * GET /settings (administrator): the model for each task and the version and label of every setting file. The
 * backend has no such endpoint yet, so a real backend answers 404 or 405 and the screen says so. Read-only.
 */
export async function getSettings(): Promise<Settings> {
  if (USE_MOCKS) return structuredClone(mockSettings);
  try {
    return toSettings(await request<RealSettings>("/settings"));
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
      throw new ApiError(e.status, "The settings endpoint is not available on this backend yet.");
    }
    throw e;
  }
}

/** A page picture link. Real links are presigned and expire after a few minutes. */
export interface PageImage {
  url: string;
  /** When the link stops working, if the backend says. */
  expiresAt?: string;
}

/**
 * Asks for the link to one page's image. The backend answers with a link that lasts about five
 * minutes, so always ask again for a fresh one: an old one may have expired. A page the backend does
 * not have (404) gives "none" and the viewer draws a blank page. Any other failure is thrown, and the
 * page-image hook turns it into the same blank page. The contract on main still has this path as a
 * TODO, but the backend serves it (getPageImage in backend/app/api/routers/documents.py).
 */
export async function getPageImage(
  caseId: string,
  documentId: string,
  page: number,
): Promise<PageImage | undefined> {
  if (USE_MOCKS) {
    const url = pageImageUrlMock(documentId, page);
    return url ? { url } : undefined;
  }
  try {
    const data = await request<{ url: string; expires_at?: string }>(
      `/cases/${caseId}/documents/${documentId}/pages/${page}`,
    );
    return { url: data.url, expiresAt: data.expires_at };
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return undefined;
    throw e;
  }
}
