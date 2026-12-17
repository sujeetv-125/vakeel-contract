"""
Pydantic schemas for the contract analysis.

Three groups:
  * Public analysis schemas (GeneralAnalysis, ClauseExtraction, RiskAssessment, ContractSummary)
    including post-hoc provenance metadata such as ``rule_id``, ``basis``, ``authority``,
    ``char_start``, ``char_end``, and ``page``.
  * LLM response schemas (LLM_RESPONSE_SCHEMAS): stripped of post-hoc / rules-only metadata so
    language models never invent rule IDs, authorities, offsets, or page numbers.
  * ContractAnalysis / SectionMeta / UsageStats: the final object returned by analyze_contract().
"""

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Enums & literals
# --------------------------------------------------------------------------- #
EngineName = Literal["rules", "gemini", "openai_compat", "hybrid"]
RiskBasis = Literal[
    "statutory_requirement",
    "commercial_best_practice",
    "heuristic_indicator",
]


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


class LLMRiskNote(BaseModel):
    concern: str
    explanation: str
    clause_reference: Optional[str] = None


class RiskNote(LLMRiskNote):
    rule_id: Optional[str] = None


class LLMGeneralAnalysis(BaseModel):
    contract_type: Optional[str] = None
    parties: list[Party] = Field(default_factory=list)
    effective_date: Optional[str] = None
    key_terms: list[KeyTerm] = Field(default_factory=list)
    important_clauses: list[ImportantClause] = Field(default_factory=list)
    potential_risks: list[LLMRiskNote] = Field(default_factory=list)
    plain_language_summary: str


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
class LLMExtractedClause(BaseModel):
    clause_type: ClauseType
    clause_number: Optional[str] = None
    clause_text: str = Field(description="Exact wording from the contract, verbatim")
    description: str


class ExtractedClause(LLMExtractedClause):
    rule_id: Optional[str] = None
    char_start: Optional[int] = Field(default=None, ge=0)
    char_end: Optional[int] = Field(default=None, ge=0)
    page: Optional[int] = Field(default=None, ge=1)


class LLMClauseExtraction(BaseModel):
    clauses: list[LLMExtractedClause] = Field(default_factory=list)
    missing_clause_types: list[ClauseType] = Field(default_factory=list)


class ClauseExtraction(BaseModel):
    clauses: list[ExtractedClause] = Field(default_factory=list)
    missing_clause_types: list[ClauseType] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 3. Risk assessment
# --------------------------------------------------------------------------- #
class LLMRisk(BaseModel):
    category: RiskCategory
    severity: Severity
    description: str
    clause_number: Optional[str] = None
    explanation: str
    mitigation: str


class Risk(LLMRisk):
    rule_id: Optional[str] = None
    basis: Optional[RiskBasis] = None
    authority: Optional[str] = None


class LLMRiskAssessment(BaseModel):
    risks: list[LLMRisk] = Field(default_factory=list)
    overall_risk_level: Severity
    overall_rationale: str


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
# Registries used by engines and orchestrator
# --------------------------------------------------------------------------- #
RESPONSE_SCHEMAS: dict[AnalysisType, type[BaseModel]] = {
    AnalysisType.GENERAL: GeneralAnalysis,
    AnalysisType.CLAUSES: ClauseExtraction,
    AnalysisType.RISKS: RiskAssessment,
    AnalysisType.SUMMARY: ContractSummary,
}

LLM_RESPONSE_SCHEMAS: dict[AnalysisType, type[BaseModel]] = {
    AnalysisType.GENERAL: LLMGeneralAnalysis,
    AnalysisType.CLAUSES: LLMClauseExtraction,
    AnalysisType.RISKS: LLMRiskAssessment,
    AnalysisType.SUMMARY: ContractSummary,
}


# --------------------------------------------------------------------------- #
# Final result (never sent to an LLM)
# --------------------------------------------------------------------------- #
class UsageStats(BaseModel):
    prompt_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    total_tokens: int = 0


class SectionMeta(BaseModel):
    """Per-section provenance so mixed-engine documents stay unambiguous."""

    engine: str
    model: str
    version: Optional[str] = None
    analyzed_at: datetime
    perspective: Optional[str] = None


class ContractAnalysis(BaseModel):
    contract_id: str
    engine: str = "gemini"
    engine_version: Optional[str] = None
    model: str
    status: AnalysisStatus
    analyzed_at: datetime
    duration_seconds: float
    perspective: Optional[str] = None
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
    section_meta: dict[str, SectionMeta] = Field(default_factory=dict)
