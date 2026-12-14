from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ContractSummary,
    GeneralAnalysis,
    RiskAssessment,
    UsageStats,
)


ContractStatus = Literal["uploaded", "in_progress", "processed", "failed"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Contract(BaseModel):
    """Internal contract document representation."""

    id: Optional[str] = Field(
        default=None,
        description="The unique identifier of the contract",
    )

    filename: str = Field(
        ...,
        description="The original uploaded filename",
    )

    original_filename: Optional[str] = Field(
        default=None,
        description="The original uploaded filename (legacy field)",
    )

    upload_date: Optional[datetime] = Field(
        default=None,
        description="Legacy upload date field; created_at is authoritative.",
    )

    created_at: datetime = Field(
        default_factory=_utc_now,
        description="UTC timestamp of when the contract was uploaded",
    )

    text_content: Optional[str] = Field(
        default=None,
        description="The extracted text content from the contract",
    )

    page_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="The number of pages in the contract",
    )

    word_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="The number of words in the contract",
    )

    status: ContractStatus = Field(
        default="uploaded",
        description="The processing status of the contract",
    )


class ContractPublic(BaseModel):
    """Allowlisted contract fields that are safe to return to API clients.

    ``_id`` is kept as a read-only compatibility alias for the previous public
    response shape. Absolute paths, extracted text, internal storage names and
    analysis lock fields are deliberately not part of this model.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(description="The unique identifier of the contract")
    mongo_id: Optional[str] = Field(
        default=None,
        alias="_id",
        serialization_alias="_id",
        description="Legacy MongoDB _id alias, identical to id",
    )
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


class ContractListResponse(BaseModel):
    contracts: list[ContractPublic]


class ContractUploadResponse(BaseModel):
    message: str
    contract_id: str
    filename: str
    size_bytes: int
    sha256: str
    created_at: datetime
    status: ContractStatus


class AnalysisRunPublic(BaseModel):
    """Latest analysis run information that is safe to expose.

    Internal run identifiers, fencing tokens and lease timestamps are kept in
    MongoDB but are intentionally absent from this model.
    """

    requested_sections: list[AnalysisType] = Field(default_factory=list)
    status: Optional[AnalysisStatus] = None
    model: Optional[str] = None
    analyzed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0)
    errors: dict[str, str] = Field(default_factory=dict)
    usage: UsageStats = Field(default_factory=UsageStats)


class AnalysisPublic(BaseModel):
    """Explicit allowlist for the saved analysis API response."""

    contract_id: str
    status: Optional[AnalysisStatus] = None
    model: Optional[str] = None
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
    def _section(cls, model_type, value):
        if not isinstance(value, dict):
            return None
        try:
            return model_type.model_validate(value)
        except ValidationError:
            # Legacy analysis documents may contain an older section shape.
            # Do not fail the whole response because one section is invalid.
            return None

    @classmethod
    def from_document(cls, document: dict) -> "AnalysisPublic":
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
            # Compatibility for analysis documents written before last_run was
            # introduced.
            last_run = AnalysisRunPublic(
                requested_sections=document.get("requested_sections") or [],
                status=document.get("status"),
                model=document.get("model"),
                analyzed_at=document.get("analyzed_at"),
                duration_seconds=document.get("duration_seconds"),
                errors=cls._errors(document.get("errors")),
                usage=document.get("usage") or UsageStats(),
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
            model=document.get("model"),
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
            last_run=last_run,
        )
