"""
Pydantic schemas for the contract analysis.

Two groups:
  * Gemini response schemas (GeneralAnalysis, ClauseExtraction, RiskAssessment, ContractSummary).
    These are sent to Gemini as the structured-output schema, so they are kept simple:
    no dict fields, no unions other than Optional.
  * ContractAnalysis / UsageStats: the final object returned by analyze_contract().
"""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #
class AnalysisType(str, Enum):
    GENERAL = "general"
    CLAUSES = "clauses"
    RISKS = "risks"
    SUMMARY = "summary"


class AnalysisStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RiskCategory(str, Enum):
    LEGAL = "legal"
    FINANCIAL = "financial"
    OPERATIONAL = "operational"
    COMPLIANCE = "compliance"
    OTHER = "other"


class ClauseType(str, Enum):
    PAYMENT = "payment"
    TERMINATION = "termination"
    CONFIDENTIALITY = "confidentiality"
    LIABILITY_INDEMNIFICATION = "liability_indemnification"
    FORCE_MAJEURE = "force_majeure"
    GOVERNING_LAW_JURISDICTION = "governing_law_jurisdiction"


# --------------------------------------------------------------------------- #
# 1. General analysis
# --------------------------------------------------------------------------- #
class Party(BaseModel):
    name: str
    role: Optional[str] = Field(None, description="e.g. Client, Vendor, Landlord")


class KeyTerm(BaseModel):
    term: str = Field(description="Short label, e.g. 'Contract duration'")
    details: str
    clause_reference: Optional[str] = None


class ImportantClause(BaseModel):
    title: str
    clause_reference: Optional[str] = None
    what_it_does: str
    why_it_matters: str


class RiskNote(BaseModel):
    concern: str
    explanation: str
    clause_reference: Optional[str] = None


class GeneralAnalysis(BaseModel):
    contract_type: Optional[str] = None
    parties: list[Party] = Field(default_factory=list)
    effective_date: Optional[str] = None
    key_terms: list[KeyTerm] = Field(default_factory=list)
    important_clauses: list[ImportantClause] = Field(default_factory=list)
    potential_risks: list[RiskNote] = Field(default_factory=list)
    plain_language_summary: str


# --------------------------------------------------------------------------- #
# 2. Clause extraction
# --------------------------------------------------------------------------- #
class ExtractedClause(BaseModel):
    clause_type: ClauseType
    clause_number: Optional[str] = None
    clause_text: str = Field(description="Exact wording from the contract, verbatim")
    description: str


class ClauseExtraction(BaseModel):
    clauses: list[ExtractedClause] = Field(default_factory=list)
    missing_clause_types: list[ClauseType] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 3. Risk assessment
# --------------------------------------------------------------------------- #
class Risk(BaseModel):
    category: RiskCategory
    severity: Severity
    description: str
    clause_number: Optional[str] = None
    explanation: str
    mitigation: str


class RiskAssessment(BaseModel):
    risks: list[Risk] = Field(default_factory=list)
    overall_risk_level: Severity
    overall_rationale: str


# --------------------------------------------------------------------------- #
# 4. Summary
# --------------------------------------------------------------------------- #
class PartyObligations(BaseModel):
    party: str
    obligations: list[str] = Field(default_factory=list)


class ContractSummary(BaseModel):
    overview: str
    key_terms: list[str] = Field(default_factory=list)
    obligations: list[PartyObligations] = Field(default_factory=list)
    duration_and_termination: Optional[str] = None
    payment_terms: Optional[str] = None
    confidentiality: Optional[str] = None
    governing_law_jurisdiction: Optional[str] = None
    signatures_and_execution: Optional[str] = None


# --------------------------------------------------------------------------- #
# Registry used by gemini_analyze.py
# --------------------------------------------------------------------------- #
RESPONSE_SCHEMAS: dict[AnalysisType, type[BaseModel]] = {
    AnalysisType.GENERAL: GeneralAnalysis,
    AnalysisType.CLAUSES: ClauseExtraction,
    AnalysisType.RISKS: RiskAssessment,
    AnalysisType.SUMMARY: ContractSummary,
}


# --------------------------------------------------------------------------- #
# Final result (never sent to Gemini)
# --------------------------------------------------------------------------- #
class UsageStats(BaseModel):
    prompt_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    total_tokens: int = 0


class ContractAnalysis(BaseModel):
    contract_id: str
    model: str
    status: AnalysisStatus
    analyzed_at: datetime
    duration_seconds: float
    general: Optional[GeneralAnalysis] = None
    clauses: Optional[ClauseExtraction] = None
    risks: Optional[RiskAssessment] = None
    summary: Optional[ContractSummary] = None
    errors: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    usage: UsageStats = Field(default_factory=UsageStats)
    prompt_version: Optional[str] = Field(
        default=None,
        description="Version of the prompts/schemas that produced this result.",
    )
