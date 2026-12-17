from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Project directories
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent


# File upload configuration
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".docx"}

MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

# Multipart framing (boundaries, headers) adds a little on top of the file itself.
UPLOAD_BODY_OVERHEAD_BYTES = 64 * 1024
# Every other endpoint only receives small JSON bodies.
MAX_JSON_BODY_BYTES = 1024 * 1024

MIN_API_KEY_LENGTH = 16

UPLOAD_DIR = PROJECT_ROOT / "uploads"
SAMPLES_DIR = PROJECT_ROOT / "samples"

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"

AnalyzerChoice = Literal["auto", "rules", "gemini", "openai_compat", "hybrid"]
OpenAIResponseFormat = Literal["json_object", "json_schema"]
_VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high", "xhigh"}


class ConfigurationError(RuntimeError):
    """The application is configured in a way that is unsafe to start with."""


class Settings(BaseSettings):
    """Application settings, validated once during startup.

    Dotenv configuration is read exclusively from the project root ``.env``
    (never from inside the ``app/`` package directory) to eliminate any risk of
    secrets living inside packaged code directories.
    """

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # MongoDB
    mongodb_uri: SecretStr = Field(
        ...,
        min_length=1,
        validation_alias="MONGODB_URI",
        description="MongoDB connection URI.",
    )

    mongodb_database: str = Field(
        default="mydb",
        min_length=1,
        validation_alias="MONGODB_DB",
        description="MongoDB database name.",
    )

    # API security & networking
    auth_enabled: bool = Field(
        default=True,
        validation_alias="AUTH_ENABLED",
        description="Require an X-API-Key header on contract and analysis routes.",
    )
    workspace_isolation_enabled: bool = Field(
        default=False,
        validation_alias="WORKSPACE_ISOLATION_ENABLED",
        description=(
            "When AUTH_ENABLED=false, isolate public browser visitors by the "
            "X-Workspace-ID header so demo uploads never collide or leak across sessions."
        ),
    )
    api_keys: Optional[SecretStr] = Field(
        default=None,
        validation_alias="API_KEYS",
        description="Comma-separated list of valid API keys.",
    )
    cors_origins: Optional[str] = Field(
        default=None,
        validation_alias="CORS_ORIGINS",
        description="Optional comma-separated CORS allowed origins.",
    )
    trust_proxy_headers: bool = Field(
        default=False,
        validation_alias="TRUST_PROXY_HEADERS",
        description="Trust X-Forwarded-For for client IP rate-limiting behind a reverse proxy.",
    )
    rate_limit_per_minute: int = Field(
        default=120,
        ge=0,
        validation_alias="RATE_LIMIT_PER_MINUTE",
        description="Requests per minute per client. 0 disables the limit.",
    )
    analysis_rate_limit_per_hour: int = Field(
        default=30,
        ge=0,
        validation_alias="ANALYSIS_RATE_LIMIT_PER_HOUR",
        description="Analysis runs per hour per client. 0 disables the limit.",
    )
    max_concurrent_jobs: int = Field(
        default=8,
        ge=1,
        le=256,
        validation_alias="MAX_CONCURRENT_JOBS",
        description="Maximum background analysis jobs running in this process.",
    )

    # Uploads & contract bounds
    store_original_files: bool = Field(
        default=False,
        validation_alias="STORE_ORIGINAL_FILES",
        description="Keep the uploaded file on disk after text extraction.",
    )
    max_pdf_pages: int = Field(
        default=500,
        gt=0,
        validation_alias="MAX_PDF_PAGES",
    )
    max_contract_chars: int = Field(
        default=2_000_000,
        gt=0,
        validation_alias=AliasChoices("MAX_CONTRACT_CHARS", "GEMINI_MAX_INPUT_CHARS"),
        description="Maximum extracted character count accepted for upload and analysis.",
    )

    # Logging & observability
    log_format: Literal["text", "json"] = Field(
        default="text",
        validation_alias="LOG_FORMAT",
    )
    metrics_enabled: bool = Field(
        default=True,
        validation_alias="METRICS_ENABLED",
        description="Expose Prometheus-compatible metrics on GET /metrics.",
    )
    metrics_require_auth: bool = Field(
        default=True,
        validation_alias="METRICS_REQUIRE_AUTH",
        description="Require X-API-Key on GET /metrics whenever AUTH_ENABLED=true.",
    )
    sse_poll_interval_seconds: float = Field(
        default=0.5,
        gt=0,
        le=30.0,
        validation_alias="SSE_POLL_INTERVAL_SECONDS",
        description="Polling interval for GET /analysis/{contract_id}/events SSE streams.",
    )

    # Analyzer selection & degradation
    analyzer: AnalyzerChoice = Field(
        default="auto",
        validation_alias="ANALYZER",
        description="Default analysis engine: auto, rules, gemini, openai_compat, or hybrid.",
    )
    fallback_to_rules: bool = Field(
        default=True,
        validation_alias="FALLBACK_TO_RULES",
        description="When an LLM section fails, run the rules engine for that section only.",
    )

    # Gemini
    gemini_api_key: Optional[SecretStr] = Field(
        default=None,
        validation_alias="GEMINI_API_KEY",
    )
    google_api_key: Optional[SecretStr] = Field(
        default=None,
        validation_alias="GOOGLE_API_KEY",
    )
    gemini_model: str = Field(
        default=DEFAULT_GEMINI_MODEL,
        validation_alias="GEMINI_MODEL",
    )
    gemini_timeout_seconds: float = Field(
        default=180.0,
        gt=0,
        validation_alias="GEMINI_TIMEOUT_SECONDS",
    )
    gemini_max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        validation_alias="GEMINI_MAX_RETRIES",
    )
    gemini_retry_base_delay: float = Field(
        default=1.0,
        ge=0,
        validation_alias="GEMINI_RETRY_BASE_DELAY",
    )
    gemini_max_output_tokens: int = Field(
        default=16384,
        gt=0,
        validation_alias="GEMINI_MAX_OUTPUT_TOKENS",
    )
    gemini_max_concurrency: int = Field(
        default=4,
        ge=1,
        le=32,
        validation_alias="GEMINI_MAX_CONCURRENCY",
    )
    gemini_store: Optional[bool] = Field(
        default=None,
        validation_alias="GEMINI_STORE",
    )
    gemini_rpm: int = Field(
        default=5,
        ge=0,
        validation_alias="GEMINI_RPM",
    )
    gemini_tpm: int = Field(
        default=250_000,
        ge=0,
        validation_alias="GEMINI_TPM",
    )
    gemini_fallback_model: Optional[str] = Field(
        default=None,
        validation_alias="GEMINI_FALLBACK_MODEL",
    )
    gemini_thinking_level: Optional[str] = Field(
        default=None,
        validation_alias="GEMINI_THINKING_LEVEL",
    )

    # OpenAI-compatible provider (OpenAI, Groq, OpenRouter, Ollama, vLLM)
    openai_compat_base_url: Optional[str] = Field(
        default=None,
        validation_alias="OPENAI_COMPAT_BASE_URL",
        description="Server-configured OpenAI-compatible base URL, e.g. http://localhost:11434/v1.",
    )
    openai_compat_model: Optional[str] = Field(
        default=None,
        validation_alias="OPENAI_COMPAT_MODEL",
        description="Model name for the OpenAI-compatible endpoint.",
    )
    openai_compat_api_key: Optional[SecretStr] = Field(
        default=None,
        validation_alias="OPENAI_COMPAT_API_KEY",
        description="Optional server API key (not required for local Ollama/vLLM).",
    )
    openai_compat_timeout_seconds: float = Field(
        default=120.0,
        gt=0,
        validation_alias="OPENAI_COMPAT_TIMEOUT_SECONDS",
    )
    openai_compat_max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        validation_alias="OPENAI_COMPAT_MAX_RETRIES",
    )
    openai_compat_retry_base_delay: float = Field(
        default=1.0,
        ge=0,
        validation_alias="OPENAI_COMPAT_RETRY_BASE_DELAY",
    )
    openai_compat_max_output_tokens: int = Field(
        default=8192,
        gt=0,
        validation_alias="OPENAI_COMPAT_MAX_OUTPUT_TOKENS",
    )
    openai_compat_max_concurrency: int = Field(
        default=4,
        ge=1,
        le=32,
        validation_alias="OPENAI_COMPAT_MAX_CONCURRENCY",
    )
    openai_compat_rpm: int = Field(
        default=0,
        ge=0,
        validation_alias="OPENAI_COMPAT_RPM",
        description="Client-side requests/minute budget for openai_compat. 0 disables.",
    )
    openai_compat_tpm: int = Field(
        default=0,
        ge=0,
        validation_alias="OPENAI_COMPAT_TPM",
        description="Client-side input tokens/minute budget for openai_compat. 0 disables.",
    )
    openai_compat_response_format: OpenAIResponseFormat = Field(
        default="json_object",
        validation_alias="OPENAI_COMPAT_RESPONSE_FORMAT",
        description="Structured output mode: json_object (broadest compatibility) or json_schema.",
    )

    @field_validator("analyzer", mode="before")
    @classmethod
    def _normalize_analyzer(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or "auto"
        return value

    @field_validator("openai_compat_response_format", mode="before")
    @classmethod
    def _normalize_openai_response_format(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or "json_object"
        return value

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _default_model_for_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_GEMINI_MODEL
        return value

    @field_validator(
        "gemini_fallback_model",
        "gemini_thinking_level",
        "openai_compat_model",
        "cors_origins",
        mode="before",
    )
    @classmethod
    def _blank_optional_values_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("gemini_thinking_level")
    @classmethod
    def _validate_thinking_level(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        lowered = value.lower()
        if lowered not in _VALID_THINKING_LEVELS:
            allowed = ", ".join(sorted(_VALID_THINKING_LEVELS))
            raise ValueError(f"GEMINI_THINKING_LEVEL must be one of: {allowed}.")
        return lowered.upper()

    @model_validator(mode="after")
    def _validate_model_thinking_compatibility(self) -> "Settings":
        if self.gemini_thinking_level == "MINIMAL":
            model_lower = self.gemini_model.lower()
            if model_lower.startswith(("gemini-3.8", "gemini-4")):
                raise ValueError(
                    f"GEMINI_THINKING_LEVEL=MINIMAL is not supported by {self.gemini_model}; "
                    "use LOW, MEDIUM, or HIGH."
                )
        return self

    @field_validator("openai_compat_base_url", mode="before")
    @classmethod
    def _validate_openai_compat_base_url(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip().rstrip("/")
            if not cleaned:
                return None
            if not cleaned.startswith(("http://", "https://")):
                raise ValueError("OPENAI_COMPAT_BASE_URL must start with http:// or https://.")
            return cleaned
        return value

    @field_validator("gemini_store", mode="before")
    @classmethod
    def _blank_store_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return None
        return value

    @property
    def mongodb_uri_value(self) -> str:
        """Return the MongoDB URI without exposing it in logs or reprs."""

        return self.mongodb_uri.get_secret_value().strip()

    @property
    def api_key_values(self) -> tuple[str, ...]:
        """Return the configured API keys without blanks or surrounding spaces."""

        if self.api_keys is None:
            return ()
        raw = self.api_keys.get_secret_value()
        return tuple(part.strip() for part in raw.split(",") if part.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        """Return configured CORS origins as a cleaned list."""

        if not self.cors_origins:
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_security_configuration(self) -> None:
        """Refuse to start an unauthenticated API unless that was explicit."""

        if not self.auth_enabled:
            return
        keys = self.api_key_values
        if not keys:
            raise ConfigurationError(
                "AUTH_ENABLED is true but API_KEYS is empty. Set API_KEYS to one or "
                "more comma-separated secrets (generate one with: python -c "
                "\"import secrets; print(secrets.token_urlsafe(32))\"), or set "
                "AUTH_ENABLED=false for local experiments only."
            )
        short = [key for key in keys if len(key) < MIN_API_KEY_LENGTH]
        if short:
            raise ConfigurationError(
                f"Every API key must be at least {MIN_API_KEY_LENGTH} characters long."
            )

    @property
    def gemini_api_key_value(self) -> Optional[str]:
        """Return GEMINI_API_KEY, falling back to GOOGLE_API_KEY when blank."""

        for secret in (self.gemini_api_key, self.google_api_key):
            if secret is None:
                continue
            value = secret.get_secret_value().strip()
            if value:
                return value
        return None

    @property
    def openai_compat_api_key_value(self) -> Optional[str]:
        """Return OPENAI_COMPAT_API_KEY when non-blank."""

        if self.openai_compat_api_key is None:
            return None
        value = self.openai_compat_api_key.get_secret_value().strip()
        return value or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the validated, process-wide settings singleton."""

    return Settings()


def reset_settings_cache() -> None:
    """Clear the cached settings (used by tests and tooling)."""

    get_settings.cache_clear()
