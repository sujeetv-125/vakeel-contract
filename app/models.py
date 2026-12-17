from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ContractSummary,
    EngineName,
    GeneralAnalysis,
    RiskAssessment,
    SectionMeta,
    UsageStats,
)


ContractStatus = Literal["uploaded", "in_progress", "processed", "failed"]


class ContractPublic(BaseModel):
    """Allowlisted contract fields that are safe to return to API clients."""

    id: str = Field(description="The unique identifier of the contract")
    filename: str = Field(description="The original uploaded filename")
    size_bytes: Optional[int] = Field(
        default=None,
        ge=0,
        description="Uploaded file size in bytes",
    )
    sha256: Optional[str] = Field(
        default=None,
        description="SHA-256 digest of the uploaded file",
    )
    created_at: Optional[datetime] = Field(
        default=None,
        description="UTC upload timestamp; absent on legacy records",
    )
    status: str = Field(
        default="uploaded",
        description="Public processing status",
    )


class PageOffsetPublic(BaseModel):
    """1-based PDF page span in character offsets."""

    page: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class ContractContentPublic(BaseModel):
    """Extracted contract text and optional PDF page spans for evidence highlighting."""

    contract_id: str
    filename: str
    char_count: int = Field(ge=0)
    text_content: str
    page_offsets: list[PageOffsetPublic] = Field(default_factory=list)


class ContractListResponse(BaseModel):
    contracts: list[ContractPublic]
    total: int = Field(default=0, ge=0, description="Contracts matching the query")
    limit: int = Field(default=0, ge=0, description="Page size that was applied")
    offset: int = Field(default=0, ge=0, description="Number of contracts skipped")


class ContractUploadResponse(BaseModel):
    message: str
    contract_id: str
    filename: str
    size_bytes: int
    sha256: str
    created_at: datetime
    status: ContractStatus
    duplicate: bool = Field(
        default=False,
        description="True when an identical file was already uploaded; the existing contract is returned.",
    )


class SampleContractPublic(BaseModel):
    """Metadata for a bundled demo contract available for one-click import."""

    id: str
    title: str
    jurisdiction: str
    description: str
    filename: str
    recommended_perspective: str
    highlights: list[str] = Field(default_factory=list)


class SampleListResponse(BaseModel):
    samples: list[SampleContractPublic] = Field(default_factory=list)


class CapabilitiesPublic(BaseModel):
    """Runtime capabilities exposed to frontends and API clients."""

    app_name: str
    version: str
    default_engine: str
    available_engines: list[str]
    fallback_to_rules: bool
    auth_enabled: bool
    workspace_isolation_enabled: bool
    allowed_extensions: list[str]
    max_file_size_mb: int
    max_pdf_pages: int
    max_contract_chars: int
    rule_packs: list[str] = Field(default_factory=list)


class AnalysisRunPublic(BaseModel):
    """Latest analysis run information that is safe to expose."""

    requested_sections: list[AnalysisType] = Field(default_factory=list)
    status: Optional[AnalysisStatus] = None
    engine: Optional[str] = None
    engine_version: Optional[str] = None
    model: Optional[str] = None
    perspective: Optional[str] = None
    analyzed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0)
    errors: dict[str, str] = Field(default_factory=dict)
    usage: UsageStats = Field(default_factory=UsageStats)
    prompt_version: Optional[str] = None


class AnalysisPublic(BaseModel):
    """Explicit allowlist for the saved analysis API response."""

    contract_id: str
    status: Optional[AnalysisStatus] = None
    engine: Optional[str] = None
    engine_version: Optional[str] = None
    model: Optional[str] = None
    perspective: Optional[str] = None
    analyzed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0)
    general: Optional[GeneralAnalysis] = None
    clauses: Optional[ClauseExtraction] = None
    risks: Optional[RiskAssessment] = None
    summary: Optional[ContractSummary] = None
    errors: dict[str, str] = Field(
        default_factory=dict,
        description="Outstanding error per analysis section; unrequested sections keep their previous error.",
    )
    warnings: list[str] = Field(default_factory=list)
    usage: Optional[UsageStats] = None
    section_updated_at: dict[str, datetime] = Field(default_factory=dict)
    section_meta: dict[str, SectionMeta] = Field(default_factory=dict)
    last_run: Optional[AnalysisRunPublic] = None

    @staticmethod
    def _errors(value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {
            str(key): str(message)
            for key, message in value.items()
            if isinstance(key, str)
        }

    @classmethod
    def _section(cls, model_type: type[BaseModel], value: Any) -> Any:
        if not isinstance(value, dict):
            return None
        try:
            return model_type.model_validate(value)
        except ValidationError:
            return None

    @staticmethod
    def _section_meta(value: Any) -> dict[str, SectionMeta]:
        if not isinstance(value, dict):
            return {}
        parsed: dict[str, SectionMeta] = {}
        for key, meta in value.items():
            if not isinstance(key, str) or not isinstance(meta, dict):
                continue
            try:
                parsed[key] = SectionMeta.model_validate(meta)
            except ValidationError:
                continue
        return parsed

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "AnalysisPublic":
        last_run_value = document.get("last_run")
        last_run = None

        if isinstance(last_run_value, dict):
            try:
                last_run = AnalysisRunPublic.model_validate(last_run_value)
            except ValidationError:
                last_run = None

        if last_run is None and any(
            key in document
            for key in ("status", "model", "analyzed_at", "duration_seconds", "usage")
        ):
            last_run = AnalysisRunPublic(
                requested_sections=document.get("requested_sections") or [],
                status=document.get("status"),
                engine=document.get("engine"),
                engine_version=document.get("engine_version"),
                model=document.get("model"),
                perspective=document.get("perspective"),
                analyzed_at=document.get("analyzed_at"),
                duration_seconds=document.get("duration_seconds"),
                errors=cls._errors(document.get("errors")),
                usage=document.get("usage") or UsageStats(),
                prompt_version=document.get("prompt_version"),
            )

        usage = document.get("usage")
        if not isinstance(usage, dict):
            usage = None

        section_updated_at = document.get("section_updated_at")
        if not isinstance(section_updated_at, dict):
            section_updated_at = {}

        return cls(
            contract_id=str(document.get("contract_id") or ""),
            status=document.get("status"),
            engine=document.get("engine"),
            engine_version=document.get("engine_version"),
            model=document.get("model"),
            perspective=document.get("perspective"),
            analyzed_at=document.get("analyzed_at"),
            duration_seconds=document.get("duration_seconds"),
            general=cls._section(GeneralAnalysis, document.get("general")),
            clauses=cls._section(ClauseExtraction, document.get("clauses")),
            risks=cls._section(RiskAssessment, document.get("risks")),
            summary=cls._section(ContractSummary, document.get("summary")),
            errors=cls._errors(document.get("errors")),
            warnings=[str(item) for item in (document.get("warnings") or [])],
            usage=usage,
            section_updated_at=section_updated_at,
            section_meta=cls._section_meta(document.get("section_meta")),
            last_run=last_run,
        )


JobState = Literal["idle", "in_progress", "succeeded", "failed"]


class AnalysisFailurePublic(BaseModel):
    """Why the most recent analysis run failed (safe, sanitized messages only)."""

    message: str
    errors: dict[str, str] = Field(default_factory=dict)
    occurred_at: Optional[datetime] = None


class AnalysisStatusPublic(BaseModel):
    """Progress of the latest analysis run for a contract."""

    contract_id: str
    state: JobState
    failure: Optional[AnalysisFailurePublic] = None
    last_run: Optional[AnalysisRunPublic] = None

    @classmethod
    def from_document(
        cls,
        contract_id: str,
        document: dict[str, Any] | None,
        *,
        in_progress: bool,
    ) -> "AnalysisStatusPublic":
        document = document or {}

        last_run = None
        raw_run = document.get("last_run")
        if isinstance(raw_run, dict):
            try:
                last_run = AnalysisRunPublic.model_validate(raw_run)
            except ValidationError:
                last_run = None

        failure = None
        raw_failure = document.get("last_failure")
        if isinstance(raw_failure, dict):
            failure = AnalysisFailurePublic(
                message=str(raw_failure.get("message") or "Analysis failed."),
                errors=AnalysisPublic._errors(raw_failure.get("errors")),
                occurred_at=raw_failure.get("occurred_at"),
            )

        if in_progress:
            state: JobState = "in_progress"
        elif failure is not None:
            state = "failed"
        elif last_run is not None:
            state = "succeeded"
        else:
            state = "idle"

        return cls(
            contract_id=contract_id,
            state=state,
            failure=failure,
            last_run=last_run,
        )


class AnalysisJobRequest(BaseModel):
    """Body for starting a background analysis job."""

    types: Optional[list[AnalysisType]] = Field(
        default=None,
        description="Which analyses to run. Default: all four.",
    )
    perspective: Optional[str] = Field(
        default=None,
        max_length=120,
        description='Assess risk for this party, e.g. "the Client".',
    )
    engine: Optional[EngineName] = Field(
        default=None,
        description="Engine override for this run (rules, gemini, openai_compat, or hybrid).",
    )


class AnalysisJobAccepted(BaseModel):
    contract_id: str
    state: Literal["in_progress"] = "in_progress"
    requested_sections: list[AnalysisType]
    status_url: str
    result_url: str


class AnalysisRunRecordPublic(AnalysisRunPublic):
    """Immutable run entry returned by ``GET /analysis/{contract_id}/runs``."""

    run_id: str


class AnalysisRunHistoryResponse(BaseModel):
    contract_id: str
    runs: list[AnalysisRunRecordPublic]
    total: int = Field(default=0, ge=0)
    limit: int = Field(default=0, ge=0)
    offset: int = Field(default=0, ge=0)


class SeverityCounts(BaseModel):
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0


class AnalysisComparisonResponse(BaseModel):
    """Structured diff between two immutable runs for the same contract."""

    contract_id: str
    run_a: AnalysisRunRecordPublic
    run_b: AnalysisRunRecordPublic
    overall_risk_level_a: Optional[str] = None
    overall_risk_level_b: Optional[str] = None
    clauses_in_both: list[str] = Field(default_factory=list)
    clauses_only_in_a: list[str] = Field(default_factory=list)
    clauses_only_in_b: list[str] = Field(default_factory=list)
    risk_count_a: int = 0
    risk_count_b: int = 0
    severity_counts_a: SeverityCounts = Field(default_factory=SeverityCounts)
    severity_counts_b: SeverityCounts = Field(default_factory=SeverityCounts)
    risk_rules_in_both: list[str] = Field(default_factory=list)
    risk_rules_only_in_a: list[str] = Field(default_factory=list)
    risk_rules_only_in_b: list[str] = Field(default_factory=list)
    risk_categories_a: dict[str, int] = Field(default_factory=dict)
    risk_categories_b: dict[str, int] = Field(default_factory=dict)
    risk_descriptions_only_in_a: list[str] = Field(default_factory=list)
    risk_descriptions_only_in_b: list[str] = Field(default_factory=list)
    warnings_only_in_a: list[str] = Field(default_factory=list)
    warnings_only_in_b: list[str] = Field(default_factory=list)
