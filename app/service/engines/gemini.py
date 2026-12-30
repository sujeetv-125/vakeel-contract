"""Gemini-backed per-section analysis engine."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections import deque
from typing import Any

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.service.engines.base import SectionResult
from app.service.errors import (
    ContractAnalysisError,
    EngineConfigurationError,
    InvalidContractInput,
    ModelResponseError,
)
from app.service.prompt import PROMPT_VERSION, SYSTEM_INSTRUCTION, build_prompt
from app.service.schemas import (
    LLM_RESPONSE_SCHEMAS,
    RESPONSE_SCHEMAS,
    AnalysisType,
    UsageStats,
)


logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.5  # conservative: English legal text is typically ~4-4.5 chars/token
PROMPT_OVERHEAD_TOKENS = 1_200
_OVERLOAD_HTTP_CODES = {500, 502, 503, 504}
_RETRYABLE_HTTP_CODES = {408, 429, *_OVERLOAD_HTTP_CODES}
_BLOCKED_FINISH_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.SPII,
    types.FinishReason.RECITATION,
}
_TRANSPORT_PACKAGES = {
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    "aiohttp",
    "requests",
    "urllib3",
}

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&](?:key|api_key|apikey|token)=)[^&\s'\"`]+"), r"\1[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:sk|gsk|fw|csk|xai)[-_][A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
)


def scrub_log_secrets(message: str) -> str:
    """Redact API keys, bearer tokens, and query-string secrets before logging."""

    cleaned = message
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _parse_fallback_models(raw: str | None) -> list[str]:
    """Parse one or more comma-separated fallback model names."""

    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _build_http_options(timeout_seconds: float) -> types.HttpOptions:
    """Configure per-request timeout and disable SDK retries so engine backoff owns retries."""

    kwargs: dict[str, Any] = {"timeout": int(timeout_seconds * 1000)}
    retry_cls = getattr(types, "HttpRetryOptions", None)
    if retry_cls is not None:
        kwargs["retry_options"] = retry_cls(attempts=1)
    return types.HttpOptions(**kwargs)


def _build_config(
    model: str,
    llm_schema: type[BaseModel],
    settings: Settings,
) -> types.GenerateContentConfig:
    """Build generation config per model so fallback models never inherit incompatible options."""

    thinking_cfg = None
    if settings.gemini_thinking_level and model.lower().startswith(
        ("gemini-2.5", "gemini-3", "gemini-4")
    ):
        thinking_cfg = types.ThinkingConfig(
            thinking_level=settings.gemini_thinking_level.upper()
        )
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=llm_schema,
        max_output_tokens=settings.gemini_max_output_tokens,
        store=settings.gemini_store,
        thinking_config=thinking_cfg,
    )


class _RateLimiter:
    """Sliding-window limiter over request count and estimated input tokens."""

    def __init__(self, rpm: int, tpm: int, window: float = 60.0) -> None:
        self.rpm = rpm
        self.tpm = tpm
        self.window = window
        self._events: deque[tuple[float, int]] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: int) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._events and now - self._events[0][0] >= self.window:
                    self._events.popleft()
                used_tokens = sum(t for _, t in self._events)
                fits_requests = not self.rpm or len(self._events) < self.rpm
                fits_tokens = not self.tpm or not self._events or used_tokens + tokens <= self.tpm
                if fits_requests and fits_tokens:
                    self._events.append((now, tokens))
                    return
                wait = self.window - (now - self._events[0][0]) + 0.05
            await asyncio.sleep(max(wait, 0.1))


def _quota_info(exc: BaseException) -> tuple[bool, float | None]:
    """For a 429: (is it a per-DAY limit?, seconds the server says to wait, if any)."""

    payload = getattr(exc, "details", None)
    items: list[Any] = []
    if isinstance(payload, dict):
        err = payload.get("error", payload)
        items = (err.get("details") if isinstance(err, dict) else None) or []
    elif isinstance(payload, list):
        items = payload

    daily = False
    retry_after: float | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        for violation in item.get("violations") or []:
            ident = f"{violation.get('quotaId', '')} {violation.get('quotaMetric', '')}".lower()
            if "perday" in ident or "per_day" in ident or "daily" in ident:
                daily = True
        delay = item.get("retryDelay")
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                retry_after = float(delay[:-1])
            except ValueError:
                pass

    if not daily:
        message = str(getattr(exc, "message", "") or "").lower()
        daily = "requests per day" in message or "perday" in message.replace(" ", "")
    return daily, retry_after


def _is_daily_quota(exc: BaseException) -> bool:
    return isinstance(exc, errors.APIError) and exc.code == 429 and _quota_info(exc)[0]


def _should_fall_back(exc: BaseException) -> bool:
    """Worth trying the fallback model: out of daily quota, rate limited, or overloaded."""

    if isinstance(exc, errors.APIError):
        return exc.code in {429, *_OVERLOAD_HTTP_CODES}
    return isinstance(exc, asyncio.TimeoutError)


def _retry_delay(exc: BaseException, attempt: int, settings: Settings) -> float:
    base = settings.gemini_retry_base_delay
    if isinstance(exc, errors.APIError) and exc.code == 429:
        _, hinted = _quota_info(exc)
        delay = min(120.0, hinted + 1.0) if hinted else min(65.0, 20.0 * (attempt + 1))
    else:
        delay = min(30.0, base * 2**attempt)
    return delay + random.uniform(0, base)  # noqa: S311 - retry jitter, not security


def _parse_response(
    response: types.GenerateContentResponse,
    schema: type[BaseModel],
) -> BaseModel:
    """Turn a raw Gemini response into a validated schema instance."""

    if not response.candidates:
        reason = getattr(response.prompt_feedback, "block_reason", None)
        raise ModelResponseError(
            f"Gemini returned no candidates (block_reason={reason}).",
            retryable=False,
        )

    finish = response.candidates[0].finish_reason
    if finish == types.FinishReason.MAX_TOKENS:
        raise ModelResponseError(
            "Output was cut off at the token limit. Raise GEMINI_MAX_OUTPUT_TOKENS.",
            retryable=False,
        )
    if finish in _BLOCKED_FINISH_REASONS:
        raise ModelResponseError(
            f"Gemini stopped the response (finish_reason={finish.name}).",
            retryable=False,
        )

    text = response.text
    if not text:
        raise ModelResponseError("Gemini returned an empty response.", retryable=True)
    try:
        return schema.model_validate_json(text)
    except ValidationError as exc:
        raise ModelResponseError(
            f"Response did not match the {schema.__name__} schema ({exc.error_count()} errors).",
            retryable=True,
        ) from exc


def _is_transport_error(exc: BaseException) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, ConnectionError)):
        return True
    return type(exc).__module__.split(".")[0] in _TRANSPORT_PACKAGES


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, errors.APIError):
        if _is_daily_quota(exc):
            return False
        return exc.code in _RETRYABLE_HTTP_CODES
    if isinstance(exc, ModelResponseError):
        return exc.retryable
    return _is_transport_error(exc)


def _describe(exc: BaseException) -> str:
    """Detailed description for server logs with API-key/token redaction."""

    if _is_daily_quota(exc):
        return (
            "Daily request quota used up for this model. The Gemini daily quota resets at "
            "midnight Pacific time. Wait, set GEMINI_FALLBACK_MODEL, or enable billing."
        )
    if isinstance(exc, errors.APIError):
        raw = f"Gemini API error {exc.code}: {getattr(exc, 'message', None) or exc}"
        return scrub_log_secrets(raw)
    if isinstance(exc, asyncio.TimeoutError):
        return "Request timed out."
    if _is_transport_error(exc):
        return scrub_log_secrets(f"Network error ({exc.__class__.__name__}): {exc}")
    return scrub_log_secrets(str(exc) or exc.__class__.__name__)


def _public_message(exc: BaseException) -> str:
    """Client-safe description: never echoes provider error bodies or internals."""

    if _is_daily_quota(exc):
        return "The daily model quota is used up. Try again after it resets."
    if isinstance(exc, errors.APIError):
        if exc.code == 429:
            return "The model provider is rate limiting requests. Try again shortly."
        if exc.code in {401, 403}:
            return f"The model provider rejected authentication (HTTP {exc.code})."
        if exc.code in _OVERLOAD_HTTP_CODES:
            return f"The model provider is temporarily unavailable (HTTP {exc.code})."
        return f"The model provider rejected the request (HTTP {exc.code})."
    if isinstance(exc, asyncio.TimeoutError):
        return "The model request timed out."
    if _is_transport_error(exc):
        return "A network error occurred while contacting the model provider."
    if isinstance(exc, ContractAnalysisError):
        return str(exc)
    return "An unexpected error occurred during analysis."


def _usage_from_metadata(
    meta: types.GenerateContentResponseUsageMetadata | None,
) -> UsageStats | None:
    if meta is None:
        return None
    return UsageStats(
        prompt_tokens=meta.prompt_token_count or 0,
        output_tokens=meta.candidates_token_count or 0,
        thought_tokens=meta.thoughts_token_count or 0,
        total_tokens=meta.total_token_count or 0,
    )


class GeminiEngine:
    """Structured contract analysis engine backed by Google Gemini."""

    name: str = "gemini"
    version: str = PROMPT_VERSION

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
        api_key_override: str | None = None,
        model_override: str | None = None,
        semaphore: asyncio.Semaphore | None = None,
        limiter: _RateLimiter | None = None,
        model_cooldowns: dict[str, float] | None = None,
        is_ephemeral: bool = False,
    ) -> None:
        self._settings = settings
        self._client = client
        self._api_key_override = (
            api_key_override.strip()
            if api_key_override and api_key_override.strip()
            else None
        )
        self._model_override = (
            model_override.strip()
            if model_override and model_override.strip()
            else None
        )
        self._semaphore = semaphore or asyncio.Semaphore(max(1, settings.gemini_max_concurrency))
        self._limiter = limiter or _RateLimiter(settings.gemini_rpm, settings.gemini_tpm)
        self._model_cooldowns: dict[str, float] = (
            model_cooldowns if model_cooldowns is not None else {}
        )
        self.is_ephemeral = is_ephemeral

    def with_api_key(
        self,
        api_key: str | None,
        *,
        model: str | None = None,
    ) -> GeminiEngine:
        """Return a request-scoped view using a caller-supplied key/model in memory only."""

        clean_key = api_key.strip() if api_key and api_key.strip() else None
        clean_model = model.strip() if model and model.strip() else None
        if not clean_key and not clean_model:
            return self
        return GeminiEngine(
            self._settings,
            api_key_override=clean_key or self._api_key_override,
            model_override=clean_model or self._model_override,
            semaphore=self._semaphore,
            limiter=self._limiter,
            model_cooldowns=self._model_cooldowns,
            is_ephemeral=True,
        )

    def _effective_api_key(self) -> str | None:
        if self._api_key_override is not None:
            return self._api_key_override
        return self._settings.gemini_api_key_value

    def _effective_model(self) -> str:
        return self._model_override or self._settings.gemini_model

    def _candidate_models(self) -> list[str]:
        primary_model = self._effective_model()
        models = [primary_model]
        if self._model_override is None:
            for fallback in _parse_fallback_models(self._settings.gemini_fallback_model):
                if fallback not in models:
                    models.append(fallback)
        return models

    def _extend_cooldown(self, model: str, delay: float) -> float:
        """Hold other requests off ``model`` for ``delay`` seconds and return that deadline."""

        until = time.monotonic() + delay
        if delay > 0 and until > self._model_cooldowns.get(model, 0.0):
            self._model_cooldowns[model] = until
        return until

    async def _wait_for_cooldown(self, model: str, already_waited: float = 0.0) -> None:
        """Sleep out a cooldown, skipping one this request has already slept through."""

        until = self._model_cooldowns.get(model, 0.0)
        remaining = until - time.monotonic()
        if until > already_waited and remaining > 0:
            await asyncio.sleep(remaining)

    def _get_client(self) -> Any:
        if self._client is None:
            api_key = self._effective_api_key()
            if not api_key:
                raise EngineConfigurationError(
                    "Gemini engine is not configured. Set GEMINI_API_KEY (or GOOGLE_API_KEY)."
                )
            self._client = genai.Client(
                api_key=api_key,
                http_options=_build_http_options(self._settings.gemini_timeout_seconds),
            )
        return self._client

    def validate_text(self, text: str) -> None:
        """Fail fast when a single request exceeds the configured Gemini TPM budget."""

        tpm = self._settings.gemini_tpm
        est_tokens = _estimate_tokens(text) + PROMPT_OVERHEAD_TOKENS
        if tpm and est_tokens > tpm:
            raise InvalidContractInput(
                f"Contract is roughly {est_tokens:,} tokens per request, above the {tpm:,} "
                "tokens-per-minute limit, so no request could ever succeed. Split the document, "
                "or if your project has a higher limit set GEMINI_TPM (0 turns this check off)."
            )

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
        rule_hints: str | None = None,
    ) -> SectionResult:
        settings = self._settings
        client = self._get_client()
        llm_schema = LLM_RESPONSE_SCHEMAS[kind]
        public_schema = RESPONSE_SCHEMAS[kind]
        contents = build_prompt(kind, text, perspective=perspective, rule_hints=rule_hints)
        est_tokens = _estimate_tokens(SYSTEM_INSTRUCTION) + _estimate_tokens(contents)
        models = self._candidate_models()

        last_exc: BaseException | None = None
        for model_index, model in enumerate(models):
            config = _build_config(model, llm_schema, settings)
            has_fallback = model_index + 1 < len(models)
            waited_until = 0.0
            for attempt in range(settings.gemini_max_retries + 1):
                await self._wait_for_cooldown(model, waited_until)
                started = time.monotonic()
                try:
                    async with self._semaphore:
                        await self._limiter.acquire(est_tokens)
                        response = await asyncio.wait_for(
                            client.aio.models.generate_content(
                                model=model,
                                contents=contents,
                                config=config,
                            ),
                            timeout=settings.gemini_timeout_seconds + 5,
                        )
                    raw_parsed = _parse_response(response, llm_schema)
                    parsed = (
                        raw_parsed
                        if llm_schema is public_schema
                        else public_schema.model_validate(raw_parsed.model_dump())
                    )
                    logger.info(
                        "engine=gemini analysis=%s ok model=%s attempt=%d seconds=%.1f",
                        kind.value,
                        model,
                        attempt + 1,
                        time.monotonic() - started,
                    )
                    return SectionResult(
                        value=parsed,
                        usage=_usage_from_metadata(response.usage_metadata),
                        model=model,
                    )
                except Exception as exc:  # noqa: BLE001 - classified below
                    last_exc = exc
                    if not _is_retryable(exc) or attempt >= settings.gemini_max_retries:
                        break
                    overloaded = (
                        isinstance(exc, errors.APIError) and exc.code in _OVERLOAD_HTTP_CODES
                    )
                    if overloaded and has_fallback and attempt >= 1:
                        break  # another model is a better bet than a longer wait on a busy one
                    delay = _retry_delay(exc, attempt, settings)
                    if isinstance(exc, errors.APIError) and exc.code in {429, *_OVERLOAD_HTTP_CODES}:
                        waited_until = self._extend_cooldown(model, delay)
                    logger.warning(
                        "engine=gemini analysis=%s model=%s attempt=%d failed (%s); retrying in %.1fs",
                        kind.value,
                        model,
                        attempt + 1,
                        _describe(exc),
                        delay,
                    )
                    await asyncio.sleep(delay)

            if has_fallback and last_exc is not None and _should_fall_back(last_exc):
                logger.warning(
                    "engine=gemini analysis=%s model=%s unavailable (%s); falling back to %s",
                    kind.value,
                    model,
                    _describe(last_exc),
                    models[model_index + 1],
                )
                continue
            break

        assert last_exc is not None
        logger.error("engine=gemini analysis=%s failed: %s", kind.value, _describe(last_exc))
        raise ContractAnalysisError(_public_message(last_exc)) from last_exc

    async def aclose(self) -> None:
        if self._client is None:
            return
        close = getattr(getattr(self._client, "aio", None), "aclose", None)
        self._client = None
        if close is not None:
            await close()
