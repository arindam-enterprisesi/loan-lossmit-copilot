"""Importing this package registers every table on ``Base.metadata`` (Alembic needs that)."""

from app.db.models import (  # noqa: F401  (the replicated SAP tables, schema ``sap``)
    sap_business_partner,
    sap_conditions,
    sap_customizing,
    sap_finance,
    sap_flows,
    sap_loan,
)
from app.db.models.agent_graph import AgentCheckpoint, AgentCheckpointWrite, AgentToolCall
from app.db.models.analysis import (
    AnalysisRun,
    AnalysisRunConfigVersion,
    Calculation,
    CompletenessResult,
    ConfigVersion,
    IncomeComponent,
)
from app.db.models.audit import AppendOnlyError, AuditEvent
from app.db.models.case_events import CaseEvent
from app.db.models.cases import Case
from app.db.models.chat import ChatConversation, ChatMessage, ChatToolCall
from app.db.models.credit import CreditInquiry, CreditScore, Tradeline
from app.db.models.documents import Document, Line, Page
from app.db.models.drafts import Draft, DraftAction, DraftVersion
from app.db.models.features import (
    BudgetLine,
    LoanRecord,
    LoanScenario,
    Obligation,
    Transaction,
)
from app.db.models.fields import ExtractionRun, Field
from app.db.models.flags import Flag
from app.db.models.guidelines import RagChunk
from app.db.models.hardship import HardshipProfile
from app.db.models.integration import DocumentSourceLink, IntegrationEvent, ReconciliationResult
from app.db.models.jobs import Job
from app.db.models.lending import (
    Application,
    ApplicationConsent,
    ApplicationOutcome,
    ApplicationVersion,
    BorrowerMessage,
    CaseStatusChange,
    FileNote,
    InformationRequest,
    LoanMatchRequest,
    LoanTermProposal,
    PolicyEvaluation,
    PolicyException,
    ServicingAccount,
    VerificationCheck,
)
from app.db.models.lm_pipeline import CaseStageRecord, ReportAnnotation
from app.db.models.loans import (
    CaseLoan,
    CaseParticipant,
    Loan,
    LoanFinancialSnapshot,
    LoanParty,
    LoanSourceLink,
)
from app.db.models.parties import Party, PartyAddress, PartyIdentifier, Tenant
from app.db.models.policy_lab import (
    PolicyAiRun,
    PolicyBacktest,
    PolicyDataset,
    PolicyDatasetRow,
    PolicyDocument,
    PolicyProposal,
    PolicyVersion,
)
from app.db.models.reports import AgentRun, Finding, Report, ReviewCondition, SignOff
from app.db.models.rules import LenderView, LenderViewCalculation, WaterfallResult
from app.db.models.timing import TimingAction, TimingItem
from app.db.models.users import User

__all__ = [
    "AgentCheckpoint",
    "AgentCheckpointWrite",
    "AgentRun",
    "AgentToolCall",
    "AnalysisRun",
    "AnalysisRunConfigVersion",
    "AppendOnlyError",
    "Application",
    "ApplicationConsent",
    "ApplicationOutcome",
    "ApplicationVersion",
    "AuditEvent",
    "BorrowerMessage",
    "BudgetLine",
    "Calculation",
    "Case",
    "CaseEvent",
    "CaseLoan",
    "CaseParticipant",
    "CaseStageRecord",
    "CaseStatusChange",
    "ChatConversation",
    "ChatMessage",
    "ChatToolCall",
    "CompletenessResult",
    "ConfigVersion",
    "CreditInquiry",
    "CreditScore",
    "Document",
    "DocumentSourceLink",
    "Draft",
    "DraftAction",
    "DraftVersion",
    "ExtractionRun",
    "Field",
    "FileNote",
    "Finding",
    "Flag",
    "HardshipProfile",
    "IncomeComponent",
    "InformationRequest",
    "IntegrationEvent",
    "Job",
    "LenderView",
    "LenderViewCalculation",
    "Line",
    "Loan",
    "LoanFinancialSnapshot",
    "LoanMatchRequest",
    "LoanParty",
    "LoanRecord",
    "LoanScenario",
    "LoanSourceLink",
    "LoanTermProposal",
    "Obligation",
    "Page",
    "Party",
    "PartyAddress",
    "PartyIdentifier",
    "PolicyAiRun",
    "PolicyBacktest",
    "PolicyDataset",
    "PolicyDatasetRow",
    "PolicyDocument",
    "PolicyEvaluation",
    "PolicyException",
    "PolicyProposal",
    "PolicyVersion",
    "RagChunk",
    "ReconciliationResult",
    "Report",
    "ReportAnnotation",
    "ReviewCondition",
    "ServicingAccount",
    "SignOff",
    "Tenant",
    "TimingAction",
    "TimingItem",
    "Tradeline",
    "Transaction",
    "User",
    "VerificationCheck",
    "WaterfallResult",
]
