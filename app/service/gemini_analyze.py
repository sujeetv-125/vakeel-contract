"""
Contract analysis with Gemini.

    from gemini_analyze import analyze_contract

    result = await analyze_contract("C-1042", contract_text)
    result.risks.overall_risk_level      # Severity.HIGH
    result.model_dump(mode="json")       # plain dict, ready for a DB or an API response

What it does:
  * Runs the four analyses (general, clauses, risks, summary) concurrently.
  * Forces Gemini to return JSON that matches the Pydantic schemas in schemas.py.
  * Retries rate limits, 5xx errors, timeouts and malformed output with backoff.
  * Paces requests client-side (requests/min and tokens/min) so the free tier is not hammered.
  * Tells a per-minute limit (wait and retry) from a per-day limit (stop, or use a fallback model).
  * Returns partial results if one analysis fails; raises only if all of them do.
  * Flags extracted clauses whose text is not found verbatim in the source.
  * Never logs contract text.

Configuration (environment variables, all optional except the key):
  GEMINI_API_KEY / GOOGLE_API_KEY   API key
  GEMINI_MODEL                      default "gemini-3.8-flash"
  GEMINI_TIMEOUT_SECONDS            per request, default 180
  GEMINI_MAX_RETRIES                default 2 (so up to 3 attempts; each retry spends a request
                                    from your daily quota)
  GEMINI_RPM                        requests per minute to allow, default 5 (free tier). 0 = no pacing
  GEMINI_TPM                        input tokens per minute to allow, default 250000. 0 = no pacing
  GEMINI_FALLBACK_MODEL             optional second model, used when the main one is out of daily
                                    quota or overloaded (503). Free-tier quotas are per model.
  GEMINI_THINKING_LEVEL             optional: minimal / low / medium / high (Gemini 3.x models).
                                    "low" uses fewer thinking tokens and answers faster.
  GEMINI_MAX_OUTPUT_TOKENS          default 16384 (includes thinking tokens)
  GEMINI_MAX_INPUT_CHARS            default 2000000
  GEMINI_MAX_CONCURRENCY            default 4
  GEMINI_STORE                      "true"/"false" to set per-request logging; unset = project default

Free tier: one contract = up to 4 requests (general, clauses, risks, summary), and the contract text
is sent with each one. With 20 requests/day that is about 5 contracts/day; run fewer analyses with
--types (e.g. "risks summary") to stretch it. Free-tier prompts may be used by Google to improve its
products, so test with sample or public contracts, not confidential ones. Check the limits your
project really has on the "Rate limit" page in Google AI Studio and set GEMINI_RPM / GEMINI_TPM to match.
"""

import argparse
import asyncio
import json
import logging
import os
import random
import re
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

try:  # works both as a package module and as a flat script folder
    from app.config import get_settings as get_app_settings
    from .prompt import SYSTEM_INSTRUCTION, build_prompt
    from .schemas import (
        RESPONSE_SCHEMAS,
        AnalysisStatus,
        AnalysisType,
        ContractAnalysis,
        UsageStats,
    )
except ImportError:  # pragma: no cover
    try:
        from app.config import get_settings as get_app_settings
    except ImportError:
        get_app_settings = None
    from prompt import SYSTEM_INSTRUCTION, build_prompt
    from schemas import (
        RESPONSE_SCHEMAS,
        AnalysisStatus,
        AnalysisType,
        ContractAnalysis,
        UsageStats,
    )

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.8-flash"
MIN_CONTRACT_CHARS = 50
CHARS_PER_TOKEN = 3.5  # conservative: real English legal text is nearer 4-4.5 chars/token
PROMPT_OVERHEAD_TOKENS = 1_200  # system instruction + analysis instructions around the contract
_RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}
# Finish reasons where retrying the same prompt will not help.
_BLOCKED_FINISH_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.SPII,
    types.FinishReason.RECITATION,
}


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class ContractAnalysisError(Exception):
    """Base class. Raised when no analysis could be completed."""

    def __init__(self, message: str, errors_by_analysis: dict[str, str] | None = None):
        super().__init__(message)
        self.errors_by_analysis = errors_by_analysis or {}


class InvalidContractInput(ContractAnalysisError, ValueError):
    """The contract id or text failed validation (nothing was sent to Gemini)."""


class ModelResponseError(ContractAnalysisError):
    """Gemini answered, but not with a usable result."""

    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _env_bool(name: str) -> bool | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    api_key: str | None = None
    model: str = DEFAULT_MODEL
    timeout_seconds: float = 180.0
    max_retries: int = 2
    retry_base_delay: float = 1.0
    max_output_tokens: int = 16384
    max_input_chars: int = 2_000_000
    max_concurrency: int = 4
    store: bool | None = None
    rpm: int = 5  # Gemini 3.8 Flash free tier; 0 disables client-side pacing
    tpm: int = 250_000  # input tokens per minute; 0 disables
    fallback_model: str | None = None
    thinking_level: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        if get_app_settings is not None:
            config = get_app_settings()
            return cls(
                api_key=config.gemini_api_key_value,
                model=config.gemini_model,
                timeout_seconds=config.gemini_timeout_seconds,
                max_retries=config.gemini_max_retries,
                max_output_tokens=config.gemini_max_output_tokens,
                max_input_chars=config.gemini_max_input_chars,
                max_concurrency=config.gemini_max_concurrency,
                store=config.gemini_store,
                rpm=config.gemini_rpm,
                tpm=config.gemini_tpm,
                fallback_model=config.gemini_fallback_model,
                thinking_level=config.gemini_thinking_level,
            )

        # Standalone-script fallback: keep the same environment variable names.
        return cls(
            api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
            model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
            timeout_seconds=float(os.getenv("GEMINI_TIMEOUT_SECONDS", "180")),
            max_retries=int(os.getenv("GEMINI_MAX_RETRIES", "2")),
            max_output_tokens=int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "16384")),
            max_input_chars=int(os.getenv("GEMINI_MAX_INPUT_CHARS", "2000000")),
            max_concurrency=int(os.getenv("GEMINI_MAX_CONCURRENCY", "4")),
            store=_env_bool("GEMINI_STORE"),
            rpm=int(os.getenv("GEMINI_RPM", "5")),
            tpm=int(os.getenv("GEMINI_TPM", "250000")),
            fallback_model=(os.getenv("GEMINI_FALLBACK_MODEL") or "").strip() or None,
            thinking_level=(os.getenv("GEMINI_THINKING_LEVEL") or "").strip() or None,
        )


_analysis_settings: Settings | None = None


def get_analysis_settings() -> Settings:
    """Return the cached analysis settings shared by all requests."""

    global _analysis_settings
    if _analysis_settings is None:
        _analysis_settings = Settings.from_env()
    return _analysis_settings


def reset_settings() -> None:
    """Drop the cached analysis settings (used by tests and tooling)."""

    global _analysis_settings
    _analysis_settings = None


_client: genai.Client | None = None


def _get_client(settings: Settings) -> genai.Client:
    """Create the shared client lazily so importing this module never needs an API key."""
    global _client
    if _client is None:
        if not settings.api_key:
            raise ContractAnalysisError(
                "No API key found. Set GEMINI_API_KEY (or GOOGLE_API_KEY) in the environment."
            )
        _client = genai.Client(
            api_key=settings.api_key,
            # SDK timeout is in milliseconds. SDK-level retries are off: we retry ourselves.
            http_options=types.HttpOptions(timeout=int(settings.timeout_seconds * 1000)),
        )
    return _client


def reset_client() -> None:
    """Drop the cached client (e.g. between event loops in tests)."""
    global _client, _limiter
    _client = None
    _limiter = None


# --------------------------------------------------------------------------- #
# Client-side pacing (free tier: a few requests/min, a few hundred thousand tokens/min)
# --------------------------------------------------------------------------- #
def _estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


class _RateLimiter:
    """Sliding-window limiter over request count and estimated input tokens."""

    def __init__(self, rpm: int, tpm: int, window: float = 60.0):
        self.rpm, self.tpm, self.window = rpm, tpm, window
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
                # an empty window always admits one request (a single oversized one is rejected earlier)
                fits_tokens = not self.tpm or not self._events or used_tokens + tokens <= self.tpm
                if fits_requests and fits_tokens:
                    self._events.append((now, tokens))
                    return
                wait = self.window - (now - self._events[0][0]) + 0.05
            await asyncio.sleep(max(wait, 0.1))


_limiter: _RateLimiter | None = None


def _get_limiter(settings: Settings) -> _RateLimiter:
    """One shared limiter: the quota is per project, not per call to analyze_contract()."""
    global _limiter
    if _limiter is None or (_limiter.rpm, _limiter.tpm) != (settings.rpm, settings.tpm):
        _limiter = _RateLimiter(settings.rpm, settings.tpm)
    return _limiter


def _quota_info(exc: BaseException) -> tuple[bool, float | None]:
    """For a 429: (is it a per-DAY limit?, seconds the server says to wait, if it says)."""
    payload = getattr(exc, "details", None)
    items: list = []
    if isinstance(payload, dict):
        err = payload.get("error", payload)
        items = (err.get("details") if isinstance(err, dict) else None) or []
    elif isinstance(payload, list):
        items = payload
    daily, retry_after = False, None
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
    """Worth trying the fallback model: out of daily quota, rate limited, or the model is overloaded."""
    return isinstance(exc, errors.APIError) and exc.code in {429, 500, 502, 503, 504}


def _retry_delay(exc: BaseException, attempt: int, settings: Settings) -> float:
    delay = min(30.0, settings.retry_base_delay * 2**attempt)
    if isinstance(exc, errors.APIError) and exc.code == 429:
        # A per-minute limit only clears when the 60 s window moves on, so a 1-2 s wait is pointless.
        _, hinted = _quota_info(exc)
        delay = min(120.0, hinted + 1.0) if hinted else min(65.0, 20.0 * (attempt + 1))
    return delay + random.uniform(0, settings.retry_base_delay)


# --------------------------------------------------------------------------- #
# Input handling
# --------------------------------------------------------------------------- #
def _clean_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{4,}", "\n\n\n", text).strip()


def _validate_input(contract_id: str, text_content: str, settings: Settings) -> str:
    if not isinstance(contract_id, str) or not contract_id.strip():
        raise InvalidContractInput("contract_id must be a non-empty string.")
    if not isinstance(text_content, str):
        raise InvalidContractInput("text_content must be a string.")
    text = _clean_text(text_content)
    if len(text) < MIN_CONTRACT_CHARS:
        raise InvalidContractInput(
            f"Contract text is too short ({len(text)} characters). "
            "If this came from a PDF or scan, text extraction may have failed."
        )
    if len(text) > settings.max_input_chars:
        raise InvalidContractInput(
            f"Contract text is too long ({len(text):,} characters; limit {settings.max_input_chars:,}). "
            "Split the document or raise GEMINI_MAX_INPUT_CHARS."
        )
    est_tokens = _estimate_tokens(text) + PROMPT_OVERHEAD_TOKENS
    if settings.tpm and est_tokens > settings.tpm:
        raise InvalidContractInput(
            f"Contract is roughly {est_tokens:,} tokens per request, above the {settings.tpm:,} "
            "tokens-per-minute limit, so no request could ever succeed. Split the document, or if your "
            "project has a higher limit set GEMINI_TPM (0 turns this check off)."
        )
    return text


# --------------------------------------------------------------------------- #
# One Gemini call
# --------------------------------------------------------------------------- #
def _parse_response(response: types.GenerateContentResponse, schema: type[BaseModel]) -> BaseModel:
    """Turn a raw response into a validated schema instance, or raise ModelResponseError."""
    if not response.candidates:
        reason = getattr(response.prompt_feedback, "block_reason", None)
        raise ModelResponseError(
            f"Gemini returned no candidates (block_reason={reason}).", retryable=False
        )

    finish = response.candidates[0].finish_reason
    if finish == types.FinishReason.MAX_TOKENS:
        raise ModelResponseError(
            "Output was cut off at the token limit. Raise GEMINI_MAX_OUTPUT_TOKENS.", retryable=False
        )
    if finish in _BLOCKED_FINISH_REASONS:
        raise ModelResponseError(f"Gemini stopped the response (finish_reason={finish.name}).", retryable=False)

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


# The SDK picks its HTTP backend at runtime (httpx, httpx2 or aiohttp depending on version and
# installed packages), so network failures are recognised by the package they come from.
_TRANSPORT_PACKAGES = {"httpx", "httpx2", "httpcore", "aiohttp", "requests", "urllib3"}


def _is_transport_error(exc: BaseException) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, ConnectionError)):
        return True
    return type(exc).__module__.split(".")[0] in _TRANSPORT_PACKAGES


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, errors.APIError):
        if _is_daily_quota(exc):  # retrying cannot help until the quota resets
            return False
        return exc.code in _RETRYABLE_HTTP_CODES
    if isinstance(exc, ModelResponseError):
        return exc.retryable
    return _is_transport_error(exc)


def _describe(exc: BaseException) -> str:
    if _is_daily_quota(exc):
        return (
            "Daily request quota used up for this model. It resets at midnight Pacific time "
            "(about 1:30 PM IST in winter, 12:30 PM in summer). Wait, set GEMINI_FALLBACK_MODEL, "
            "or enable billing in Google AI Studio."
        )
    if isinstance(exc, errors.APIError):
        return f"Gemini API error {exc.code}: {getattr(exc, 'message', None) or exc}"
    if isinstance(exc, asyncio.TimeoutError):
        return "Request timed out."
    if _is_transport_error(exc):
        return f"Network error ({exc.__class__.__name__}): {exc}"
    return str(exc) or exc.__class__.__name__


async def _run_analysis(
    client: genai.Client,
    settings: Settings,
    semaphore: asyncio.Semaphore,
    limiter: _RateLimiter,
    analysis_type: AnalysisType,
    text: str,
    perspective: str | None,
    contract_id: str,
) -> tuple[BaseModel, types.GenerateContentResponseUsageMetadata | None, str]:
    schema = RESPONSE_SCHEMAS[analysis_type]
    contents = build_prompt(analysis_type, text, perspective=perspective)
    est_tokens = _estimate_tokens(SYSTEM_INSTRUCTION) + _estimate_tokens(contents)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=schema,
        max_output_tokens=settings.max_output_tokens,
        store=settings.store,
        thinking_config=(
            types.ThinkingConfig(thinking_level=settings.thinking_level.upper())
            if settings.thinking_level
            else None
        ),
        # temperature/top_p/top_k are deprecated on current Gemini models, so they are not sent.
    )
    models = [settings.model]
    if settings.fallback_model and settings.fallback_model != settings.model:
        models.append(settings.fallback_model)

    last_exc: BaseException | None = None
    for model_index, model in enumerate(models):
        for attempt in range(settings.max_retries + 1):
            started = time.monotonic()
            try:
                async with semaphore:  # limit parallel requests, not the wait between retries
                    await limiter.acquire(est_tokens)  # every attempt, retries included, uses quota
                    response = await asyncio.wait_for(
                        client.aio.models.generate_content(model=model, contents=contents, config=config),
                        timeout=settings.timeout_seconds + 5,  # backstop; the SDK's own timeout fires first
                    )
                parsed = _parse_response(response, schema)
                logger.info(
                    "contract=%s analysis=%s ok model=%s attempt=%d seconds=%.1f",
                    contract_id, analysis_type.value, model, attempt + 1, time.monotonic() - started,
                )
                return parsed, response.usage_metadata, model
            except Exception as exc:  # noqa: BLE001 - classified below
                last_exc = exc
                if not _is_retryable(exc) or attempt >= settings.max_retries:
                    break
                delay = _retry_delay(exc, attempt, settings)
                logger.warning(
                    "contract=%s analysis=%s model=%s attempt=%d failed (%s); retrying in %.1fs",
                    contract_id, analysis_type.value, model, attempt + 1, _describe(exc), delay,
                )
                await asyncio.sleep(delay)
        if model_index + 1 < len(models) and last_exc is not None and _should_fall_back(last_exc):
            logger.warning(
                "contract=%s analysis=%s model=%s unavailable (%s); falling back to %s",
                contract_id, analysis_type.value, model, _describe(last_exc), models[model_index + 1],
            )
            continue
        break

    assert last_exc is not None
    raise last_exc


# --------------------------------------------------------------------------- #
# Post-processing
# --------------------------------------------------------------------------- #
def _normalize_for_match(s: str) -> str:
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s).strip().casefold()


def _verify_clause_quotes(clauses, source_text: str) -> list[str]:
    """Warn about extracted clauses whose text is not found verbatim in the contract."""
    haystack = _normalize_for_match(source_text)
    warnings: list[str] = []
    for clause in clauses.clauses:
        # "..." marks omissions, so check each quoted segment on its own.
        segments = [
            _normalize_for_match(seg)
            for seg in re.split(r"\.\.\.|\u2026", clause.clause_text)
        ]
        segments = [seg for seg in segments if len(seg) >= 15]
        if segments and not all(seg in haystack for seg in segments):
            where = f" (clause {clause.clause_number})" if clause.clause_number else ""
            warnings.append(
                f"{clause.clause_type.value} clause{where}: quoted text not found verbatim in the "
                "contract; it may be paraphrased. Check against the source."
            )
    return warnings


def _add_usage(total: UsageStats, meta: types.GenerateContentResponseUsageMetadata | None) -> None:
    if meta is None:
        return
    total.prompt_tokens += meta.prompt_token_count or 0
    total.output_tokens += meta.candidates_token_count or 0
    total.thought_tokens += meta.thoughts_token_count or 0
    total.total_tokens += meta.total_token_count or 0


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
async def analyze_contract(
    contract_id: str,
    text_content: str,
    analysis_types: Iterable[AnalysisType | str] | None = None,
    *,
    perspective: str | None = None,
    settings: Settings | None = None,
    client: genai.Client | None = None,
) -> ContractAnalysis:
    """
    Analyze one contract with Gemini.

    Args:
        contract_id:    Your identifier for the contract (used in logs and in the result).
        text_content:   Full contract text.
        analysis_types: Subset to run, e.g. ["risks", "summary"]. Default: all four.
        perspective:    Optional party to assess risk for, e.g. "the Client". Default: neutral.
        settings:       Override configuration. Default: read from environment variables.
        client:         Inject a pre-built genai.Client (useful in tests).

    Returns:
        ContractAnalysis. `status` is COMPLETE, or PARTIAL when some analyses failed (see `errors`).

    Raises:
        InvalidContractInput:  bad id/text; nothing was sent.
        ContractAnalysisError: every requested analysis failed.
    """
    settings = settings or get_analysis_settings()
    text = _validate_input(contract_id, text_content, settings)
    requested = list(dict.fromkeys(AnalysisType(t) for t in (analysis_types or AnalysisType)))
    if not requested:
        raise InvalidContractInput("analysis_types must not be empty.")

    client = client or _get_client(settings)
    semaphore = asyncio.Semaphore(max(1, settings.max_concurrency))
    limiter = _get_limiter(settings)
    started = time.monotonic()
    logger.info(
        "contract=%s starting analyses=%s chars=%d model=%s",
        contract_id, [t.value for t in requested], len(text), settings.model,
    )

    if settings.tpm:
        minutes = len(requested) * (_estimate_tokens(text) + PROMPT_OVERHEAD_TOKENS) / settings.tpm
        if minutes > 1:
            logger.info(
                "contract=%s will take at least ~%.0f min: the contract is sent %d times and the "
                "tokens-per-minute limit is %d", contract_id, minutes, len(requested), settings.tpm,
            )

    outcomes = await asyncio.gather(
        *(
            _run_analysis(client, settings, semaphore, limiter, t, text, perspective, contract_id)
            for t in requested
        ),
        return_exceptions=True,
    )

    results: dict[str, BaseModel] = {}
    failures: dict[str, str] = {}
    usage = UsageStats()
    models_used: list[str] = []
    for analysis_type, outcome in zip(requested, outcomes):
        if isinstance(outcome, BaseException):
            failures[analysis_type.value] = _describe(outcome)
            logger.error("contract=%s analysis=%s failed: %s", contract_id, analysis_type.value, failures[analysis_type.value])
        else:
            parsed, meta, model_used = outcome
            models_used.append(model_used)
            results[analysis_type.value] = parsed
            _add_usage(usage, meta)

    if not results:
        raise ContractAnalysisError(
            f"All {len(requested)} analyses failed for contract {contract_id}.", failures
        )

    warnings: list[str] = []
    if "clauses" in results:
        warnings = _verify_clause_quotes(results["clauses"], text)

    analysis = ContractAnalysis(
        contract_id=contract_id,
        model=", ".join(dict.fromkeys(models_used)) or settings.model,
        status=AnalysisStatus.PARTIAL if failures else AnalysisStatus.COMPLETE,
        analyzed_at=datetime.now(timezone.utc),
        duration_seconds=round(time.monotonic() - started, 2),
        general=results.get("general"),
        clauses=results.get("clauses"),
        risks=results.get("risks"),
        summary=results.get("summary"),
        errors=failures,
        warnings=warnings,
        usage=usage,
    )
    logger.info(
        "contract=%s done status=%s seconds=%.1f tokens=%d",
        contract_id, analysis.status.value, analysis.duration_seconds, usage.total_tokens,
    )
    return analysis


# --------------------------------------------------------------------------- #
# Command line:  python gemini_analyze.py contract.txt --types risks summary
# --------------------------------------------------------------------------- #
async def _cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Analyze a contract text file with Gemini.")
    parser.add_argument("file", help="Path to a UTF-8 text file containing the contract.")
    parser.add_argument("--id", default=None, help="Contract id (default: file name).")
    parser.add_argument("--types", nargs="+", choices=[t.value for t in AnalysisType], help="Analyses to run (default: all).")
    parser.add_argument("--perspective", help='Assess risk for this party, e.g. "the Client".')
    parser.add_argument("--out", help="Write JSON here instead of stdout.")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(args.file, encoding="utf-8") as fh:
        text = fh.read()

    try:
        result = await analyze_contract(
            args.id or os.path.basename(args.file), text, args.types, perspective=args.perspective
        )
    except ContractAnalysisError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        for name, message in exc.errors_by_analysis.items():
            print(f"  - {name}: {message}", file=sys.stderr)
        return 1
    finally:
        close = getattr(getattr(_client, "aio", None), "aclose", None)
        if close is not None:
            await close()

    payload = json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(payload)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli(sys.argv[1:])))