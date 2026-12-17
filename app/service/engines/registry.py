"""Engine registry built once during application startup, with SSRF-safe BYOK support."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from app.config import Settings
from app.service.engines.base import AnalysisEngine
from app.service.engines.gemini import GeminiEngine
from app.service.engines.hybrid import HybridEngine
from app.service.engines.openai_compat import OpenAICompatAnalyzer
from app.service.engines.rules import RulesEngine
from app.service.errors import EngineConfigurationError


# Public HTTPS LLM API hosts permitted for per-request X-LLM-Base-URL overrides.
# An explicit allowlist prevents SSRF against internal networks or cloud metadata endpoints.
TRUSTED_BYOK_HOSTS: frozenset[str] = frozenset(
    {
        "api.openai.com",
        "api.groq.com",
        "openrouter.ai",
        "api.mistral.ai",
        "api.deepseek.com",
        "api.together.xyz",
        "api.fireworks.ai",
        "api.cerebras.ai",
        "api.x.ai",
        "generativelanguage.googleapis.com",
    }
)

_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,120}$")


def validate_byok_base_url(raw_url: str | None) -> str | None:
    """Validate caller-supplied ``X-LLM-Base-URL`` against the public HTTPS allowlist."""

    if raw_url is None or not raw_url.strip():
        return None
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or host not in TRUSTED_BYOK_HOSTS
    ):
        allowed = ", ".join(sorted(TRUSTED_BYOK_HOSTS))
        raise EngineConfigurationError(
            f"Unsupported X-LLM-Base-URL host. Allowed HTTPS providers: {allowed}."
        )
    return cleaned


def validate_byok_model(raw_model: str | None) -> str | None:
    if raw_model is None or not raw_model.strip():
        return None
    cleaned = raw_model.strip()
    if not _SAFE_MODEL_RE.match(cleaned):
        raise EngineConfigurationError("X-LLM-Model contains invalid characters.")
    return cleaned


class EngineRegistry:
    """Holds configured analysis engines and resolves the active engine per request."""

    def __init__(
        self,
        engines: dict[str, AnalysisEngine],
        default_engine: str,
        *,
        fallback_to_rules: bool = True,
        settings: Settings | None = None,
    ) -> None:
        self._engines = dict(engines)
        self._default_engine = default_engine
        self._fallback_to_rules = fallback_to_rules
        self._settings = settings

    @classmethod
    def from_settings(cls, settings: Settings) -> EngineRegistry:
        rules_engine = RulesEngine()
        engines: dict[str, AnalysisEngine] = {
            "rules": rules_engine,
        }
        if settings.gemini_api_key_value:
            engines["gemini"] = GeminiEngine(settings)
        if settings.openai_compat_base_url and settings.openai_compat_model:
            engines["openai_compat"] = OpenAICompatAnalyzer(settings)

        llm_primary = engines.get("gemini") or engines.get("openai_compat")
        if llm_primary is not None:
            engines["hybrid"] = HybridEngine(
                rules_engine=rules_engine,
                llm_engine=llm_primary,
            )

        if settings.analyzer == "auto":
            if "gemini" in engines:
                default_engine = "gemini"
            elif "openai_compat" in engines:
                default_engine = "openai_compat"
            else:
                default_engine = "rules"
        else:
            default_engine = settings.analyzer

        return cls(
            engines=engines,
            default_engine=default_engine,
            fallback_to_rules=settings.fallback_to_rules,
            settings=settings,
        )

    @property
    def default_engine(self) -> str:
        return self._default_engine

    @property
    def available_engines(self) -> tuple[str, ...]:
        return tuple(sorted(self._engines))

    def _build_byok_gemini(
        self,
        api_key: str,
        model: str | None,
    ) -> AnalysisEngine:
        existing = self._engines.get("gemini")
        if isinstance(existing, GeminiEngine):
            return existing.with_api_key(api_key, model=model)
        if self._settings is None:
            raise EngineConfigurationError("Gemini engine is not configured on this server.")
        return GeminiEngine(
            self._settings,
            api_key_override=api_key,
            model_override=model,
            is_ephemeral=True,
        )

    def _build_byok_openai_compat(
        self,
        api_key: str,
        base_url: str | None,
        model: str | None,
    ) -> AnalysisEngine:
        existing = self._engines.get("openai_compat")
        if isinstance(existing, OpenAICompatAnalyzer) and base_url is None and model is None:
            return existing.with_api_key(api_key)
        if self._settings is None:
            raise EngineConfigurationError("OpenAI-compatible engine is not configured on this server.")
        return OpenAICompatAnalyzer(
            self._settings,
            api_key_override=api_key,
            base_url_override=base_url,
            model_override=model,
            owns_client=True,
            is_ephemeral=True,
        )

    def resolve(
        self,
        requested: str | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ) -> AnalysisEngine:
        """Return the requested engine (or server default), supporting per-request BYOK."""

        target = requested or self._default_engine
        clean_key = api_key.strip() if api_key and api_key.strip() else None
        clean_base_url = validate_byok_base_url(base_url)
        clean_model = validate_byok_model(model)

        # Dynamic BYOK resolution works even when the server starts in offline rules-only mode.
        if clean_key and target != "rules":
            if target == "gemini":
                return self._build_byok_gemini(clean_key, clean_model)
            if target == "openai_compat":
                return self._build_byok_openai_compat(clean_key, clean_base_url, clean_model)
            if target == "hybrid":
                rules_engine = self._engines.get("rules")
                if rules_engine is None:
                    raise EngineConfigurationError("Rules engine is required for hybrid mode.")
                if clean_base_url is not None or (
                    "gemini" not in self._engines
                    and "openai_compat" in self._engines
                    and clean_model is None
                ):
                    llm_engine = self._build_byok_openai_compat(
                        clean_key, clean_base_url, clean_model
                    )
                else:
                    llm_engine = self._build_byok_gemini(clean_key, clean_model)
                return HybridEngine(
                    rules_engine=rules_engine,
                    llm_engine=llm_engine,
                    is_ephemeral=bool(getattr(llm_engine, "is_ephemeral", False)),
                )

        engine = self._engines.get(target)
        if engine is not None:
            if clean_key and hasattr(engine, "with_api_key"):
                return engine.with_api_key(clean_key)
            return engine

        available = ", ".join(self.available_engines) or "none"
        raise EngineConfigurationError(
            f"Analysis engine '{target}' is not configured (available: {available}). "
            "Supply an X-LLM-API-Key header to run LLM or hybrid analysis with your own key."
        )

    def fallback_engine(self, primary: AnalysisEngine) -> AnalysisEngine | None:
        """Return the rules engine for per-section fallback when enabled and distinct."""

        if not self._fallback_to_rules or primary.name == "rules":
            return None
        return self._engines.get("rules")

    async def aclose(self) -> None:
        for engine in self._engines.values():
            close = getattr(engine, "aclose", None)
            if close is not None:
                await close()
