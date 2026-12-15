"""Domain exceptions shared across repositories, services, and routes."""

from __future__ import annotations


class InvalidContractIdError(ValueError):
    """Raised when a contract ID is not a valid 24-character hex ObjectId."""


class ContractNotFoundError(Exception):
    """Raised when a contract does not exist or is not owned by the caller."""


class AnalysisNotFoundError(Exception):
    """Raised when no saved analysis exists for a contract."""


class ContractEmptyTextError(Exception):
    """Raised when a contract has no extracted text content."""


class DatabaseUnavailableError(Exception):
    """Raised when MongoDB cannot be reached or an operation fails unexpectedly."""


class UploadValidationError(Exception):
    """Raised for invalid filenames, disallowed extensions, or empty uploads."""


class UploadTooLargeError(Exception):
    """Raised when an uploaded file exceeds the configured byte limit."""


class UploadContentMismatchError(Exception):
    """Raised when sniffed file bytes contradict the declared extension."""


class UploadUnprocessableError(Exception):
    """Raised when text cannot be extracted or exceeds configured limits."""


class UploadDuplicateConflictError(Exception):
    """Raised when a concurrent duplicate upload cannot be resolved cleanly."""


class UploadStorageError(Exception):
    """Raised when reading, writing, or persisting an uploaded file fails."""


class AnalysisConflictError(Exception):
    """Raised when an operation conflicts with an active analysis lease."""


class AnalysisLeaseLost(AnalysisConflictError):
    """Raised when a lease-dependent write can no longer prove ownership."""


class AnalysisCapacityError(Exception):
    """Raised when the process-wide concurrent background-job cap is reached."""

    def __init__(self, message: str, *, retry_after: int = 30) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AnalysisPersistenceError(Exception):
    """Raised when the atomic analysis persistence write itself fails."""


class ContractAnalysisError(Exception):
    """Base error raised when an analysis cannot be completed."""

    def __init__(
        self,
        message: str,
        errors_by_analysis: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.errors_by_analysis = errors_by_analysis or {}


class InvalidContractInput(ContractAnalysisError, ValueError):
    """The contract ID, text, or requested types failed validation."""


class EngineConfigurationError(ContractAnalysisError):
    """The requested or default analysis engine is not configured."""


class ModelResponseError(ContractAnalysisError):
    """A model provider answered, but not with a usable structured result."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable
