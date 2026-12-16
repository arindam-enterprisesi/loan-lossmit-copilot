"""Closed value sets shared by the database models and the API.

Values are copied from ``contracts/openapi.yaml``. The database stores them as
VARCHAR with a CHECK constraint (not a Postgres enum type), so adding a value
later is an ordinary migration.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    UNDERWRITER = "underwriter"  # covers the loan processor or underwriter role
    LOSS_MITIGATION = "loss_mitigation"
    ADMIN = "admin"
    BORROWER = "borrower"  # applies through the portal; holds no staff permission


class Permission(StrEnum):
    """What a route asks for. Which roles hold each one is set in config/auth.yaml."""

    STAFF = "staff.access"
    UNDERWRITING_REVIEW = "underwriting.review"
    LOSS_MITIGATION_ACT = "loss_mitigation.act"
    BORROWER_APPLY = "borrower.apply"
    POLICY_VIEW = "policy.view"
    POLICY_EDIT = "policy.edit"
    POLICY_REVIEW = "policy.review"


class Pillar(StrEnum):
    UNDERWRITING = "underwriting"
    LOSS_MITIGATION = "loss_mitigation"


class EmploymentType(StrEnum):
    WAGE_EARNER = "wage_earner"
    SELF_EMPLOYED = "self_employed"
    RETIRED = "retired"
    OTHER = "other"


class Certainty(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    TYPE_NEEDED = "type_needed"
    NEEDS_REVIEW = "needs_review"
    REVIEWED = "reviewed"
    FAILED = "failed"


class ReviewStatus(StrEnum):
    UNREVIEWED = "unreviewed"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"
    REJECTED = "rejected"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


# The next two come from docs/database-schema.md; the contract does not mention them.
class DocTypeSource(StrEnum):
    """Who decided ``documents.doc_type``: the classifier or a person."""

    AI = "ai"
    USER = "user"


class ReadBy(StrEnum):
    """How a page's text was read."""

    TEXT_LAYER = "text_layer"
    TESSERACT = "tesseract"


class FlagSeverity(StrEnum):
    """The contract's Severity values."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class FlagStatus(StrEnum):
    """docs/database-schema.md: open until a person, or a re-run of its check, closes it."""

    OPEN = "open"
    RESOLVED = "resolved"
    OVERRIDDEN = "overridden"


class ConfigKind(StrEnum):
    """docs/database-schema.md, ``config_versions.kind``: which settings file a version is of."""

    CHECKLIST = "checklist"
    INCOME_METHOD = "income_method"
    THRESHOLDS = "thresholds"
    RULE_SET = "rule_set"
    LLM = "llm"
    TEMPLATES = "templates"
    PIPELINE_SETTINGS = "pipeline_settings"  # the loss mitigation pipeline's own settings
    CREDIT_POLICY = "credit_policy"  # the personal loan policy pack


class ConfigLabel(StrEnum):
    """Every setting is labelled (CLAUDE.md rule 4)."""

    ILLUSTRATIVE = "illustrative"
    AUTHORITATIVE = "authoritative"


class AnalysisFeature(StrEnum):
    """``analysis_runs.feature``: what a run is of."""

    INCOME = "income"
    ASSETS = "assets"
    CREDIT = "credit"
    HARDSHIP = "hardship"
    UNDERWRITING = "underwriting"
    LM_RECOMMENDATION = "lm_recommendation"
    COMPLETENESS = "completeness"
    LM_PIPELINE = "lm_pipeline"  # one pass through the loss mitigation stages
    LM_COMMUNICATION = "lm_communication"
    PERSONAL_LOAN = "personal_loan"  # affordability and policy checks, and the credit memo


class AnalysisStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class HardshipSource(StrEnum):
    """``hardship_profiles.source``: who or what produced the reading."""

    MODEL = "model"  # hardship@1 read the letter
    SEEDED_SAMPLE = "seeded_sample"  # the Feature Design 7.8 example, stored without a model call


class TransactionCategory(StrEnum):
    """``transactions.category``: the fixed list of Feature Design 3.5.

    Mirrors ``app.prompts.schemas.transactions.TransactionCategory`` (a test keeps them equal), so
    the database layer does not import the prompts package.
    """

    PAYROLL_DEPOSIT = "payroll deposit"
    OTHER_INCOME_DEPOSIT = "other income deposit"
    TRANSFER_IN = "transfer in"
    TRANSFER_OUT = "transfer out"
    HOUSING_PAYMENT = "housing payment"
    LOAN_PAYMENT = "loan payment"
    CREDIT_CARD_PAYMENT = "credit card payment"
    UTILITY = "utility"
    INSURANCE = "insurance"
    EVERYDAY_SPENDING = "everyday spending"
    OVERDRAFT_OR_RETURNED_ITEM_FEE = "overdraft or returned-item fee"
    OTHER_FEE = "other fee"
    REFUND = "refund"
    OTHER = "other"


class TransactionDirection(StrEnum):
    """Which way money moved. ``transactions.amount`` is always the size, never negative."""

    CREDIT = "credit"
    DEBIT = "debit"


class CategorySource(StrEnum):
    """Who decided ``transactions.category``: the labelling model or a person."""

    AI = "ai"
    USER = "user"


class ObligationSource(StrEnum):
    """Where a recurring debt was found (Feature Design 3.2)."""

    BANK = "bank"
    CREDIT_REPORT = "credit_report"
    BOTH = "both"


class LoanRecordSource(StrEnum):
    """``loan_records.source``: where the servicing record came from.

    ``synthetic`` is the simulated demo record. ``sap_replica`` is a record built from the
    replicated SAP FS-CML tables (schema ``sap``) and linked to its canonical loan.
    """

    SYNTHETIC = "synthetic"
    SAP_REPLICA = "sap_replica"


class ReportKind(StrEnum):
    """``reports.kind``: which pillar's report it is."""

    UNDERWRITING = "underwriting"
    LM_RECOMMENDATION = "lm_recommendation"
    CREDIT_MEMO = "credit_memo"


class ReportStatus(StrEnum):
    """A report is a draft until a person has reviewed it; a sign-off records that review.

    ``signed_off`` says a person reviewed the report. It is not a decision (rule 3).
    """

    DRAFT = "draft"
    IN_REVIEW = "in_review"
    SIGNED_OFF = "signed_off"


class ReportSource(StrEnum):
    """Who wrote a report: the agents, or the seeded sample the demo starts from."""

    AGENTS = "agents"
    SEEDED_SAMPLE = "seeded_sample"


class ReviewPriority(StrEnum):
    """Review order for findings and conditions. It describes what to look at first, never
    eligibility (Feature Design 6.5)."""

    SIGNIFICANT = "significant"
    ATTENTION = "attention"
    INFORMATION = "information"


class ConditionSource(StrEnum):
    AGENT = "agent"
    USER = "user"


class ConditionDecision(StrEnum):
    """What the reviewer did with a suggested condition. Recording it is not a loan decision."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    EDITED = "edited"
    REJECTED = "rejected"


class AgentName(StrEnum):
    """The three agents a person can re-run alone (the rerun endpoints take this)."""

    RESEARCHER = "researcher"
    WRITER = "writer"
    CRITIC = "critic"


class AgentRunName(StrEnum):
    """Every name the run log and the tool-call log can carry: the three above, plus the
    Supervisor and the Researcher's sub-agents. Only ``AgentName`` can be re-run alone; re-running
    the Researcher re-runs its sub-agents with it."""

    RESEARCHER = "researcher"
    WRITER = "writer"
    CRITIC = "critic"
    SUPERVISOR = "supervisor"
    GUIDELINE_RESEARCHER = "guideline_researcher"
    WHATIF_ANALYST = "whatif_analyst"
    REGULATION_RESEARCHER = "regulation_researcher"
    COMMUNICATIONS_DRAFTER = "communications_drafter"


class AgentRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class WaterfallOption(StrEnum):
    """The loss mitigation options in waterfall order (Feature Design 8.3)."""

    REPAYMENT_PLAN = "repayment_plan"
    FORBEARANCE = "forbearance"
    PAYMENT_DEFERRAL = "payment_deferral"
    LOAN_MODIFICATION = "loan_modification"
    SHORT_SALE = "short_sale"
    DEED_IN_LIEU = "deed_in_lieu"


class WaterfallStatus(StrEnum):
    """What the rules found for an option. ``met`` says its conditions are met, nothing more."""

    MET = "met"
    NOT_MET = "not_met"
    NOT_EVALUABLE = "not_evaluable"
    NOT_REACHED = "not_reached"
    NEEDS_CONFIRMATION = "needs_confirmation"


class PipelineStage(StrEnum):
    """``case_stage_records.stage``: the stages of a loss mitigation case, in order."""

    INTAKE = "intake"
    DOCUMENTS = "documents"
    HARDSHIP_READING = "hardship_reading"
    BUDGET = "budget"
    CONFIRMATION = "confirmation"
    RULES = "rules"
    RESEARCH = "research"
    REPORT = "report"


class CaseStageOutcome(StrEnum):
    """``case_stage_records.outcome``: how one attempt at a stage ended. Whether a ``done`` stage
    is out of date is computed from its input fingerprint, never stored."""

    DONE = "done"
    WAITING = "waiting"  # on a person: the confirmation pause
    BLOCKED = "blocked"  # something is missing
    FAILED = "failed"


class ReportSection(StrEnum):
    """``report_annotations.section``: where a person's note sits in a recommendation report."""

    WATERFALL = "waterfall"
    LENDER_VIEW = "lender_view"
    BORROWER_SITUATION = "borrower_situation"
    OPTIONS = "options"
    MISSING_INFORMATION = "missing_information"
    COMPLIANCE_POINTS = "compliance_points"
    ITEMS_FOR_HUMAN_REVIEW = "items_for_human_review"


class CaseEventKind(StrEnum):
    """``case_events.kind``: the dates a person records on a loss mitigation case. A request for
    assistance is the ``application_received`` event."""

    APPLICATION_RECEIVED = "application_received"
    APPLICATION_COMPLETE = "application_complete"
    EARLIEST_UNPAID_DUE_DATE = "earliest_unpaid_due_date"
    FORECLOSURE_SALE_DATE = "foreclosure_sale_date"
    FIRST_FORECLOSURE_FILING = "first_foreclosure_filing"


class TimingActionKind(StrEnum):
    """``timing_actions.kind``: what a person did about a timing item."""

    DEALT_WITH = "dealt_with"
    HOLD_OVERRIDE = "hold_override"


class SignOffStage(StrEnum):
    """``sign_offs.stage``: whose record it is, the first reviewer's or the second's."""

    FIRST = "first"
    SECOND = "second"


class SignOffOutcome(StrEnum):
    """``sign_offs.outcome``: a review recorded, or a second reviewer's return with a reason.
    Neither is a decision."""

    REVIEWED = "reviewed"
    RETURNED = "returned"


class TimingStep(StrEnum):
    """``timing_actions.step``: a step an open timing item may hold."""

    RELEASE = "release"
    SIGN_OFF = "sign_off"


class DraftType(StrEnum):
    """``drafts.type``: the case communications (Feature Design 9)."""

    CASE_SUMMARY = "case_summary"
    MISSING_DOCUMENT_REQUEST = "missing_document_request"
    BORROWER_STATUS_UPDATE = "borrower_status_update"


class DraftSectionKind(StrEnum):
    """What may write a draft section: ``fixed`` is copied word for word, ``list`` and ``facts``
    are built by code, and only ``free`` is written by AI and edited by people."""

    FIXED = "fixed"
    LIST = "list"
    FACTS = "facts"
    FREE = "free"


class DraftOrigin(StrEnum):
    """``draft_versions.origin``."""

    GENERATED = "generated"
    EDITED = "edited"
    REGENERATED = "regenerated"


class DraftActionKind(StrEnum):
    """``draft_actions.kind``: what a person recorded about a version. Neither sends anything."""

    REVIEWED = "reviewed"
    RELEASED = "released"


class IncomeComponentKind(StrEnum):
    """``income_components.component`` (Feature Design 2.3: earnings are grouped by type)."""

    BASE = "base"
    OVERTIME = "overtime"
    BONUS = "bonus"
    COMMISSION = "commission"


class CompletenessOverall(StrEnum):
    """FSD section 7. The contract's overall status has only complete and incomplete."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    NEEDS_REVIEW = "needs_review"


class DocumentType(StrEnum):
    """The contract's document types.

    Not enforced by a database CHECK: document types are administrator-managed
    configuration (Schema Registry, CPS-03), so ``documents.doc_type`` is plain
    text and the API validates it against this list.
    """

    PAY_STUB = "pay_stub"
    BANK_STATEMENT = "bank_statement"
    TAX_RETURN_1040 = "tax_return_1040"
    W2 = "w2"
    CREDIT_REPORT = "credit_report"
    MORTGAGE_ASSISTANCE_APPLICATION = "mortgage_assistance_application"
    MORTGAGE_STATEMENT = "mortgage_statement"
    BENEFITS_LETTER = "benefits_letter"
    EXPENSE_BILL = "expense_bill"
    HARDSHIP_LETTER = "hardship_letter"
    NATIONAL_ID = "national_id"
    PASSPORT = "passport"
    PROOF_OF_ADDRESS = "proof_of_address"
    JOB_LETTER = "job_letter"
    UNRECOGNIZED = "unrecognized"


class PartyType(StrEnum):
    """``parties.party_type``: what kind of party it is (SAP ``BUT000.TYPE`` 1, 2 and 3)."""

    INDIVIDUAL = "individual"
    ORGANIZATION = "organization"
    GROUP = "group"


class LoanPartyRelationship(StrEnum):
    """``loan_parties.relationship_type``: how a party relates to a loan."""

    BORROWER = "borrower"
    CO_BORROWER = "co_borrower"
    GUARANTOR = "guarantor"
    PAYEE = "payee"
    OTHER = "other"


class ParticipantRole(StrEnum):
    """``case_participants.participant_role``: a party's role in a mortgage case."""

    BORROWER = "borrower"
    CO_BORROWER = "co_borrower"
    GUARANTOR = "guarantor"


class CaseLoanRelationship(StrEnum):
    """``case_loans.relationship_type``: the loan a case is about, or one related to it."""

    PRIMARY = "primary"
    RELATED = "related"


class FinancialType(StrEnum):
    """``loan_financial_snapshots.financial_type``. One meaning per value, never a bare amount."""

    ORIGINAL_AMOUNT = "original_amount"
    COMMITMENT_AMOUNT = "commitment_amount"
    CURRENT_LOAN_AMOUNT = "current_loan_amount"
    OUTSTANDING_PRINCIPAL = "outstanding_principal"
    SCHEDULED_PAYMENT = "scheduled_payment"
    ARREARS_AMOUNT = "arrears_amount"


class VerificationStatus(StrEnum):
    """``loan_financial_snapshots.verification_status``: a person's check, not a decision."""

    PENDING = "pending"
    VERIFIED = "verified"
    DISPUTED = "disputed"


class IntegrationEventType(StrEnum):
    """``integration_events.event_type``: what happened to the source record."""

    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


class ProcessingStatus(StrEnum):
    """``integration_events.processing_status``."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class ReconciliationStatus(StrEnum):
    """``reconciliation_results.reconciliation_status``: where a SAP-versus-AI difference stands.

    ``resolved`` and ``rejected`` record that a person reviewed the difference (who, when and
    why). They are not decisions about the borrower or the loan.
    """

    PENDING = "pending"
    MATCHED = "matched"
    MISMATCH = "mismatch"
    UNDER_REVIEW = "under_review"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class Product(StrEnum):
    """``cases.product``. ``cases.pillar`` stays the workflow."""

    MORTGAGE = "mortgage"
    PERSONAL_LOAN = "personal_loan"


class Market(StrEnum):
    US = "US"
    BARBADOS = "BB"


class CaseSource(StrEnum):
    STAFF = "staff"
    BORROWER = "borrower"


class CaseStatus(StrEnum):
    """``cases.status`` and nowhere else (docs/state-machines.md). ``open`` is a case that staff
    created: it has no borrower-facing flow. None of these states an outcome."""

    OPEN = "open"
    DRAFT = "draft"
    SUBMITTED = "submitted"
    CHECKING_DOCUMENTS = "checking_documents"
    WITH_OUR_TEAM = "with_our_team"
    MORE_INFORMATION_NEEDED = "more_information_needed"
    WAITING_FOR_RESPONSE = "waiting_for_response"
    OUTCOME_RECORDED = "outcome_recorded"
    WITHDRAWN = "withdrawn"  # by the borrower; the file is closed to changes


class SuppliedBy(StrEnum):
    STAFF = "staff"
    BORROWER = "borrower"
    BANK = "bank"


class RequestStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class CheckKind(StrEnum):
    """Checks a person records; code cannot make them."""

    EMPLOYER = "employer"
    SANCTIONS_AML = "sanctions_aml"
    EXISTING_EXPOSURE = "existing_exposure"
    OTHER_INCOME = "other_income"  # only where the borrower declares some


class FileNoteKind(StrEnum):
    """What a person noted on a file before an outcome."""

    LOOKED_AT = "looked_at"  # a mismatch or a "for review" result
    CONDITION_MET = "condition_met"
    PAID_OFF = "paid_off"  # an existing debt this loan pays off


class CheckResult(StrEnum):
    CLEAR = "clear"
    ISSUE_FOUND = "issue_found"


class EvaluationMode(StrEnum):
    LIVE = "live"
    WHAT_IF = "what_if"
    SHADOW = "shadow"
    BACKTEST = "backtest"


class Lane(StrEnum):
    """Where a file sits in the queue. The first that applies wins, in this order."""

    INFORMATION_MISSING = "information_missing"
    OUTSIDE_POLICY = "outside_policy"
    EXCEPTIONS_TO_REVIEW = "exceptions_to_review"
    NO_EXCEPTIONS_FOUND = "no_exceptions_found"


class ExceptionStatus(StrEnum):
    RAISED = "raised"
    REVIEWED = "reviewed"
    RETURNED = "returned"


class Outcome(StrEnum):
    """What a person records about an application. Code never sets or suggests it."""

    PROCEED = "proceed"
    DO_NOT_PROCEED = "do_not_proceed"
    REFER = "refer"


class ProposalStatus(StrEnum):
    SENT = "sent"
    ACCEPTED = "accepted"
    NOT_ACCEPTED = "not_accepted"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"  # unanswered for longer than BB-22 allows


class MatchStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"


class ChatRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class PolicyDatasetSource(StrEnum):
    SYNTHETIC = "synthetic"
    IMPORTED = "imported"


class PolicyDatasetStatus(StrEnum):
    READY = "ready"
    BLOCKED = "blocked"  # too many rows left out to be backtested


class PolicyProposalState(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    NOT_ACCEPTED = "not_accepted"
    RETURNED = "returned"


class PolicyProposalOrigin(StrEnum):
    MANUAL = "manual"
    ADVISOR = "advisor"
    DOCUMENT = "document"
    COPILOT = "copilot"


class PolicyWorkStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class PolicyAiUse(StrEnum):
    ADVISOR = "advisor"
    REPORT = "report"
    EXTRACTION = "extraction"
