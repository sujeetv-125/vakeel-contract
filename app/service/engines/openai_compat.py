"""OpenAI-compatible per-section analysis engine (OpenAI, Groq, OpenRouter, Ollama, vLLM)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import random
import re
import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.service.engines.base import SectionResult
from app.service.engines.gemini import (
    PROMPT_OVERHEAD_TOKENS,
    _estimate_tokens,
    _RateLimiter,
)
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

_RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


class _ProviderHTTPError(Exception):
    """Internal wrapper for non-2xx responses from the OpenAI-compatible endpoint."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse both numeric delta-seconds and RFC 9110 HTTP-date Retry-After headers."""

    if not header_value:
        return None
    stripped = header_value.strip()
    try:
        seconds = float(stripped)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        target = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, OverflowError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    delta = (target - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, delta)


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip()
    return cleaned


def _parse_chat_completion(
    payload: dict[str, Any],
    schema: type[BaseModel],
) -> tuple[BaseModel, UsageStats | None]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelResponseError(
            "Model provider returned no completion choices.",
            retryable=True,
        )

    first = choices[0]
    if not isinstance(first, dict):
        raise ModelResponseError("Malformed completion choice.", retryable=True)

    finish_reason = first.get("finish_reason")
    if finish_reason == "length":
        raise ModelResponseError(
            "Output was cut off at the token limit. Raise OPENAI_COMPAT_MAX_OUTPUT_TOKENS.",
            retryable=False,
        )
    if finish_reason == "content_filter":
        raise ModelResponseError(
            "Model provider stopped the response (finish_reason=content_filter).",
            retryable=False,
        )

    message = first.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        text_parts = [
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        content = "\n".join(text_parts)

    if not isinstance(content, str) or not content.strip():
        raise ModelResponseError("Model provider returned an empty response.", retryable=True)

    cleaned = _strip_json_fences(content)
    try:
        parsed = schema.model_validate_json(cleaned)
    except ValidationError as exc:
        raise ModelResponseError(
            f"Response did not match the {schema.__name__} schema ({exc.error_count()} errors).",
            retryable=True,
        ) from exc

    usage: UsageStats | None = None
    raw_usage = payload.get("usage")
    if isinstance(raw_usage, dict):
        prompt_tokens = int(raw_usage.get("prompt_tokens") or 0)
        output_tokens = int(raw_usage.get("completion_tokens") or 0)
        total_tokens = int(raw_usage.get("total_tokens") or (prompt_tokens + output_tokens))
        usage = UsageStats(
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            thought_tokens=0,
            total_tokens=total_tokens,
        )

    return parsed, usage


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, _ProviderHTTPError):
        return exc.status_code in _RETRYABLE_HTTP_CODES
    if isinstance(exc, ModelResponseError):
        return exc.retryable
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError, asyncio.TimeoutError, ConnectionError))


def _retry_delay(exc: BaseException, attempt: int, base: float) -> float:
    delay = min(30.0, base * 2**attempt)
    if isinstance(exc, _ProviderHTTPError) and exc.status_code == 429:
        if exc.retry_after is not None:
            delay = min(120.0, exc.retry_after + 0.5)
        else:
            delay = min(60.0, 10.0 * (attempt + 1))
    return delay + random.uniform(0, base)  # noqa: S311 - retry jitter, not security


def _public_message(exc: BaseException) -> str:
    """Client-safe message: never echoes provider bodies, URLs, or API keys."""

    if isinstance(exc, _ProviderHTTPError):
        if exc.status_code == 429:
            return "The model provider is rate limiting requests. Try again shortly."
        if exc.status_code in {401, 403}:
            return f"The model provider rejected authentication (HTTP {exc.status_code})."
        if exc.status_code in {500, 502, 503, 504}:
            return f"The model provider is temporarily unavailable (HTTP {exc.status_code})."
        return f"The model provider rejected the request (HTTP {exc.status_code})."
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        return "The model request timed out."
    if isinstance(exc, (httpx.TransportError, ConnectionError)):
        return "A network error occurred while contacting the model provider."
    if isinstance(exc, ContractAnalysisError):
        return str(exc)
    return "An unexpected error occurred during analysis."


class OpenAICompatAnalyzer:
    """Per-section analyzer speaking the OpenAI Chat Completions JSON API."""

    name: str = "openai_compat"
    version: str = PROMPT_VERSION

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        api_key_override: str | None = None,
        base_url_override: str | None = None,
        model_override: str | None = None,
        owns_client: bool = True,
        semaphore: asyncio.Semaphore | None = None,
        limiter: _RateLimiter | None = None,
        is_ephemeral: bool = False,
    ) -> None:
        effective_base = (base_url_override or settings.openai_compat_base_url or "").strip().rstrip("/")
        effective_model = (model_override or settings.openai_compat_model or "").strip()
        if not effective_base or not effective_model:
            raise EngineConfigurationError(
                "OpenAI-compatible engine requires OPENAI_COMPAT_BASE_URL and OPENAI_COMPAT_MODEL "
                "(or per-request X-LLM-Base-URL and X-LLM-Model headers)."
            )
        self._settings = settings
        self._base_url = effective_base
        self._model = effective_model
        # Kept strictly in memory; never logged or persisted.
        self._api_key_override = api_key_override.strip() if api_key_override and api_key_override.strip() else None
        self._client = client
        self._owns_client = owns_client
        self._semaphore = semaphore or asyncio.Semaphore(max(1, settings.openai_compat_max_concurrency))
        self._limiter = limiter or _RateLimiter(
            settings.openai_compat_rpm,
            settings.openai_compat_tpm,
        )
        self.is_ephemeral = is_ephemeral

    def with_api_key(
        self,
        api_key: str | None,
        *,
        base_url: str | None = None,
        model: str | None = None,
    ) -> OpenAICompatAnalyzer:
        """Return a request-scoped view using caller-supplied credentials in memory only."""

        clean_key = api_key.strip() if api_key and api_key.strip() else None
        clean_base = base_url.strip().rstrip("/") if base_url and base_url.strip() else None
        clean_model = model.strip() if model and model.strip() else None
        if not clean_key and not clean_base and not clean_model:
            return self
        return OpenAICompatAnalyzer(
            self._settings,
            client=self._get_client(),
            api_key_override=clean_key or self._api_key_override,
            base_url_override=clean_base or self._base_url,
            model_override=clean_model or self._model,
            owns_client=False,
            semaphore=self._semaphore,
            limiter=self._limiter,
            is_ephemeral=False,
        )

    def validate_text(self, text: str) -> None:
        """Fail fast when a single request exceeds the configured TPM budget."""

        tpm = self._settings.openai_compat_tpm
        est_tokens = _estimate_tokens(text) + PROMPT_OVERHEAD_TOKENS
        if tpm and est_tokens > tpm:
            raise InvalidContractInput(
                f"Contract is roughly {est_tokens:,} tokens per request, above the {tpm:,} "
                "tokens-per-minute limit, so no request could ever succeed. Split the document, "
                "or raise OPENAI_COMPAT_TPM (0 turns this check off)."
            )

    def _effective_api_key(self) -> str | None:
        if self._api_key_override is not None:
            return self._api_key_override
        return self._settings.openai_compat_api_key_value

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.openai_compat_timeout_seconds)
            )
        return self._client

    def _system_instruction_for(self, schema: type[BaseModel]) -> str:
        schema_json = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        return (
            f"{SYSTEM_INSTRUCTION}\n\n"
            "Return ONLY a single valid JSON object conforming strictly to this JSON Schema "
            "(no markdown fences, no commentary):\n"
            f"{schema_json}"
        )

    def _response_format_for(
        self,
        schema: type[BaseModel],
        *,
        use_json_schema: bool,
    ) -> dict[str, Any]:
        if use_json_schema:
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                },
            }
        return {"type": "json_object"}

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

        headers: dict[str, str] = {"Content-Type": "application/json"}
        api_key = self._effective_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        system_msg = self._system_instruction_for(llm_schema)
        user_msg = build_prompt(kind, text, perspective=perspective, rule_hints=rule_hints)
        est_tokens = _estimate_tokens(system_msg) + _estimate_tokens(user_msg)
        use_json_schema = settings.openai_compat_response_format == "json_schema"
        url = f"{self._base_url}/chat/completions"

        last_exc: BaseException | None = None
        for attempt in range(settings.openai_compat_max_retries + 1):
            started = time.monotonic()
            body = {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
                "response_format": self._response_format_for(
                    llm_schema, use_json_schema=use_json_schema
                ),
                "max_tokens": settings.openai_compat_max_output_tokens,
            }
            try:
                async with self._semaphore:
                    await self._limiter.acquire(est_tokens)
                    resp = await asyncio.wait_for(
                        client.post(url, headers=headers, json=body),
                        timeout=settings.openai_compat_timeout_seconds + 5,
                    )

                # Some OpenAI-compatible gateways/local servers reject response_format=json_schema
                # with HTTP 400; gracefully fall back to json_object once.
                if resp.status_code == 400 and use_json_schema:
                    logger.warning(
                        "engine=openai_compat analysis=%s model=%s rejected json_schema (HTTP 400); "
                        "retrying with json_object",
                        kind.value,
                        self._model,
                    )
                    use_json_schema = False
                    body["response_format"] = self._response_format_for(
                        llm_schema, use_json_schema=False
                    )
                    async with self._semaphore:
                        await self._limiter.acquire(est_tokens)
                        resp = await asyncio.wait_for(
                            client.post(url, headers=headers, json=body),
                            timeout=settings.openai_compat_timeout_seconds + 5,
                        )

                if resp.status_code >= 400:
                    raise _ProviderHTTPError(
                        resp.status_code,
                        f"HTTP {resp.status_code}",
                        retry_after=_parse_retry_after(resp.headers.get("retry-after")),
                    )

                try:
                    data = resp.json()
                except ValueError as exc:
                    raise ModelResponseError(
                        "Model provider returned non-JSON HTTP response.",
                        retryable=True,
                    ) from exc

                if not isinstance(data, dict):
                    raise ModelResponseError(
                        "Model provider returned an unexpected JSON root type.",
                        retryable=True,
                    )

                raw_parsed, usage = _parse_chat_completion(data, llm_schema)
                parsed = (
                    raw_parsed
                    if llm_schema is public_schema
                    else public_schema.model_validate(raw_parsed.model_dump())
                )
                returned_model = str(data.get("model") or self._model)
                logger.info(
                    "engine=openai_compat analysis=%s ok model=%s attempt=%d seconds=%.1f",
                    kind.value,
                    returned_model,
                    attempt + 1,
                    time.monotonic() - started,
                )
                return SectionResult(
                    value=parsed,
                    usage=usage,
                    model=returned_model,
                )
            except Exception as exc:  # noqa: BLE001 - classified below
                last_exc = exc
                if not _is_retryable(exc) or attempt >= settings.openai_compat_max_retries:
                    break
                delay = _retry_delay(exc, attempt, settings.openai_compat_retry_base_delay)
                logger.warning(
                    "engine=openai_compat analysis=%s model=%s attempt=%d failed (%s); retrying in %.1fs",
                    kind.value,
                    self._model,
                    attempt + 1,
                    exc.__class__.__name__,
                    delay,
                )
                await asyncio.sleep(delay)

        assert last_exc is not None
        logger.error(
            "engine=openai_compat analysis=%s model=%s failed (%s)",
            kind.value,
            self._model,
            last_exc.__class__.__name__,
        )
        raise ContractAnalysisError(_public_message(last_exc)) from last_exc

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None
