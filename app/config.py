from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Project directories
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent


# File upload configuration
ALLOWED_EXTENSIONS = {".pdf", ".txt"}

MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

UPLOAD_DIR = PROJECT_ROOT / "uploads"

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class Settings(BaseSettings):
    """Application settings, validated once during startup.

    Environment variable names are unchanged.  Dotenv files are read from
    ``app/.env`` and then the project root, so root values win when both files
    define the same key (matching the previous load order).
    """

    model_config = SettingsConfigDict(
        env_file=(
            str(BASE_DIR / ".env"),
            str(PROJECT_ROOT / ".env"),
        ),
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
    gemini_max_output_tokens: int = Field(
        default=16384,
        gt=0,
        validation_alias="GEMINI_MAX_OUTPUT_TOKENS",
    )
    gemini_max_input_chars: int = Field(
        default=2_000_000,
        gt=0,
        validation_alias="GEMINI_MAX_INPUT_CHARS",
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

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _default_model_for_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_GEMINI_MODEL
        return value

    @field_validator(
        "gemini_fallback_model",
        "gemini_thinking_level",
        mode="before",
    )
    @classmethod
    def _blank_optional_values_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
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
    def gemini_api_key_value(self) -> Optional[str]:
        """Return GEMINI_API_KEY, falling back to GOOGLE_API_KEY when blank."""

        for secret in (self.gemini_api_key, self.google_api_key):
            if secret is None:
                continue
            value = secret.get_secret_value().strip()
            if value:
                return value
        return None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the validated, process-wide settings singleton."""

    return Settings()


def reset_settings_cache() -> None:
    """Clear the cached settings (used by tests and tooling)."""

    get_settings.cache_clear()
