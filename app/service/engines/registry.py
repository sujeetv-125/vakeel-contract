"""Engine registry built once during application startup."""

from __future__ import annotations

from app.config import Settings
from app.service.engines.base import AnalysisEngine
from app.service.engines.gemini import GeminiEngine
from app.service.engines.hybrid import HybridEngine
from app.service.engines.openai_compat import OpenAICompatAnalyzer
from app.service.engines.rules import RulesEngine
from app.service.errors import EngineConfigurationError


class EngineRegistry:
    """Holds configured analysis engines and resolves the active engine per request."""

    def __init__(
        self,
        engines: dict[str, AnalysisEngine],
        default_engine: str,
        *,
        fallback_to_rules: bool = True,
    ) -> None:
        self._engines = dict(engines)
        self._default_engine = default_engine
        self._fallback_to_rules = fallback_to_rules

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
        )

    @property
    def default_engine(self) -> str:
        return self._default_engine

    @property
    def available_engines(self) -> tuple[str, ...]:
        return tuple(sorted(self._engines))

    def resolve(
        self,
        requested: str | None = None,
        *,
        api_key: str | None = None,
    ) -> AnalysisEngine:
        """Return the requested engine (or server default), or raise EngineConfigurationError."""

        target = requested or self._default_engine
        engine = self._engines.get(target)
        if engine is not None:
            if api_key and hasattr(engine, "with_api_key"):
                return engine.with_api_key(api_key)
            return engine

        available = ", ".join(self.available_engines) or "none"
        raise EngineConfigurationError(
            f"Analysis engine '{target}' is not configured (available: {available})."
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
