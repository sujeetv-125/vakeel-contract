"""Unit tests for the Gemini engine, registry, and provider-neutral orchestrator."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from google.genai import errors, types

from app.config import Settings
from app.service import orchestrator
from app.service.engines import gemini as g
from app.service.engines.registry import EngineRegistry
from app.service.errors import (
    ContractAnalysisError,
    EngineConfigurationError,
    InvalidContractInput,
    ModelResponseError,
)
from app.service.prompt import PROMPT_VERSION
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ClauseType,
    ExtractedClause,
    LLMRiskAssessment,
    RiskAssessment,
    Severity,
)


CONTRACT = "This Agreement is made between Acme Ltd and Beta LLC for consulting services. " * 4
RISKS_JSON = LLMRiskAssessment(
    risks=[], overall_risk_level=Severity.LOW, overall_rationale="Nothing alarming."
).model_dump_json()


def api_error(code: int, message="boom", details=None) -> errors.APIError:
    body = {"error": {"message": message, "details": details or []}}
    return errors.APIError(code, body)


def daily_quota_error() -> errors.APIError:
    return api_error(
        429,
        "Quota exceeded",
        [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}],
    )


def per_minute_error(retry_delay="12s") -> errors.APIError:
    return api_error(
        429,
        "Rate limited",
        [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}], "retryDelay": retry_delay}],
    )


def response(text: str | None, finish=types.FinishReason.STOP, *, tokens=10):
    parts = [types.Part(text=text)] if text is not None else []
    return types.GenerateContentResponse(
        candidates=[types.Candidate(finish_reason=finish, content=types.Content(role="model", parts=parts))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=tokens, candidates_token_count=tokens, total_token_count=tokens * 2
        ),
    )


class FakeModels:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[str] = []

    async def generate_content(self, *, model, contents, config):
        self.calls.append(model)
        outcome = self.handler(model, contents, config)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def fake_client(handler) -> SimpleNamespace:
    return SimpleNamespace(aio=SimpleNamespace(models=FakeModels(handler)))


def scripted(*outcomes):
    queue = list(outcomes)
    return lambda model, contents, config: queue.pop(0)


def settings(**overrides) -> Settings:
    values: dict[str, object] = {
        "MONGODB_URI": "mongodb://localhost:27017",
        "GEMINI_API_KEY": "test-api-key",
        "GEMINI_MODEL": "primary-model",
        "GEMINI_FALLBACK_MODEL": None,
        "GEMINI_MAX_RETRIES": 2,
        "GEMINI_RETRY_BASE_DELAY": 0.0,
        "GEMINI_RPM": 0,
        "GEMINI_TPM": 0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real waiting between retries and record the requested delays."""

    delays: list[float] = []

    async def fake_sleep(delay, *args):
        delays.append(delay)

    monkeypatch.setattr(g.asyncio, "sleep", fake_sleep)
    return delays


class TestRateLimiter:
    async def test_request_cap_makes_the_next_call_wait_for_the_window(self):
        limiter = g._RateLimiter(rpm=2, tpm=0, window=0.3)
        started = time.monotonic()
        for _ in range(3):
            await limiter.acquire(10)
        assert time.monotonic() - started >= 0.25

    async def test_token_cap_makes_the_next_call_wait(self):
        limiter = g._RateLimiter(rpm=0, tpm=100, window=0.3)
        started = time.monotonic()
        await limiter.acquire(60)
        await limiter.acquire(60)
        assert time.monotonic() - started >= 0.25

    async def test_calls_under_the_limits_do_not_wait(self):
        limiter = g._RateLimiter(rpm=5, tpm=1000, window=60)
        started = time.monotonic()
        for _ in range(5):
            await limiter.acquire(100)
        assert time.monotonic() - started < 0.2

    async def test_disabled_limiter_never_waits(self):
        limiter = g._RateLimiter(rpm=0, tpm=0, window=60)
        for _ in range(20):
            await limiter.acquire(10**6)

    async def test_a_single_oversized_request_is_admitted_when_the_window_is_empty(self):
        limiter = g._RateLimiter(rpm=0, tpm=100, window=60)
        await asyncio.wait_for(limiter.acquire(500), timeout=1)


class TestQuotaClassification:
    def test_daily_quota_is_detected_from_the_violation_id(self):
        daily, _ = g._quota_info(daily_quota_error())
        assert daily is True
        assert g._is_daily_quota(daily_quota_error())

    def test_per_minute_limit_is_not_daily_and_exposes_the_retry_hint(self):
        daily, retry_after = g._quota_info(per_minute_error("12s"))
        assert daily is False
        assert retry_after == 12.0

    def test_daily_quota_is_detected_from_the_message_as_a_fallback(self):
        error = api_error(429, "You exceeded your current quota: requests per day")
        assert g._quota_info(error)[0] is True

    def test_malformed_details_do_not_crash(self):
        assert g._quota_info(errors.APIError(429, "plain string")) == (False, None)
        assert g._quota_info(ValueError("x")) == (False, None)

    def test_only_429_can_be_a_daily_quota_error(self):
        assert not g._is_daily_quota(api_error(503, "requests per day"))


class TestRetryPolicy:
    @pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
    def test_transient_http_errors_are_retryable(self, code):
        error = per_minute_error() if code == 429 else api_error(code)
        assert g._is_retryable(error)

    @pytest.mark.parametrize("code", [400, 401, 403, 404])
    def test_client_errors_are_not_retryable(self, code):
        assert not g._is_retryable(api_error(code))

    def test_daily_quota_is_never_retried(self):
        assert not g._is_retryable(daily_quota_error())

    def test_timeouts_and_connection_errors_are_retryable(self):
        assert g._is_retryable(TimeoutError())
        assert g._is_retryable(ConnectionResetError())

    def test_model_response_errors_follow_their_own_flag(self):
        assert g._is_retryable(ModelResponseError("x", retryable=True))
        assert not g._is_retryable(ModelResponseError("x", retryable=False))

    def test_unknown_errors_are_not_retryable(self):
        assert not g._is_retryable(KeyError("x"))

    def test_fallback_is_for_overload_and_rate_limits_only(self):
        assert g._should_fall_back(daily_quota_error())
        assert g._should_fall_back(api_error(503))
        assert not g._should_fall_back(api_error(400))
        assert not g._should_fall_back(ValueError())

    def test_backoff_is_exponential_and_capped(self):
        s = settings(GEMINI_RETRY_BASE_DELAY=1.0)
        delays = [g._retry_delay(api_error(503), attempt, s) for attempt in (0, 1, 2)]
        assert 1.0 <= delays[0] <= 2.0 and 2.0 <= delays[1] <= 3.0 and 4.0 <= delays[2] <= 5.0
        assert g._retry_delay(api_error(503), 20, s) <= 31.0

    def test_per_minute_429_waits_for_the_server_hint(self):
        s = settings()
        assert g._retry_delay(per_minute_error("12s"), 0, s) == 13.0

    def test_per_minute_429_without_a_hint_waits_a_long_time(self):
        s = settings()
        assert g._retry_delay(api_error(429, "Rate limited"), 0, s) == 20.0
        assert g._retry_delay(api_error(429, "Rate limited"), 5, s) == 65.0


class TestParseResponse:
    def test_valid_json_becomes_a_schema_instance(self):
        parsed = g._parse_response(response(RISKS_JSON), RiskAssessment)
        assert parsed.overall_risk_level is Severity.LOW

    def test_no_candidates_is_permanent(self):
        with pytest.raises(ModelResponseError) as raised:
            g._parse_response(types.GenerateContentResponse(candidates=[]), RiskAssessment)
        assert raised.value.retryable is False

    def test_token_limit_is_permanent(self):
        with pytest.raises(ModelResponseError, match="token limit") as raised:
            g._parse_response(response("{", types.FinishReason.MAX_TOKENS), RiskAssessment)
        assert raised.value.retryable is False

    def test_safety_block_is_permanent(self):
        with pytest.raises(ModelResponseError) as raised:
            g._parse_response(response("x", types.FinishReason.SAFETY), RiskAssessment)
        assert raised.value.retryable is False

    def test_empty_text_is_retryable(self):
        with pytest.raises(ModelResponseError) as raised:
            g._parse_response(response(None), RiskAssessment)
        assert raised.value.retryable is True

    def test_schema_mismatch_is_retryable(self):
        with pytest.raises(ModelResponseError, match="schema") as raised:
            g._parse_response(response('{"unexpected": true}'), RiskAssessment)
        assert raised.value.retryable is True

    def test_malformed_json_is_retryable(self):
        with pytest.raises(ModelResponseError) as raised:
            g._parse_response(response("not json"), RiskAssessment)
        assert raised.value.retryable is True


class TestInputValidation:
    def test_text_is_normalised(self):
        cleaned = orchestrator._validate_input(
            "c1",
            "Line one\r\n\x00\n\n\n\n\n\nLine two " + "x" * 60,
        )
        assert "\x00" not in cleaned and "\r" not in cleaned
        assert "\n\n\n\n" not in cleaned

    @pytest.mark.parametrize("bad_id", ["", "   ", None, 5])
    def test_bad_contract_ids_are_rejected(self, bad_id):
        with pytest.raises(InvalidContractInput):
            orchestrator._validate_input(bad_id, CONTRACT)

    def test_non_string_text_is_rejected(self):
        with pytest.raises(InvalidContractInput):
            orchestrator._validate_input("c1", None)  # type: ignore[arg-type]

    def test_too_short_text_is_rejected(self):
        with pytest.raises(InvalidContractInput, match="too short"):
            orchestrator._validate_input("c1", "tiny")

    def test_too_long_text_is_rejected(self):
        with pytest.raises(InvalidContractInput, match="too long"):
            orchestrator._validate_input("c1", CONTRACT, max_input_chars=100)

    def test_text_exceeding_the_token_budget_can_never_succeed(self):
        engine = g.GeminiEngine(settings(GEMINI_TPM=500), client=fake_client(scripted()))
        with pytest.raises(InvalidContractInput, match="tokens"):
            engine.validate_text(CONTRACT)

    def test_token_check_can_be_disabled(self):
        engine = g.GeminiEngine(settings(GEMINI_TPM=0), client=fake_client(scripted()))
        engine.validate_text(CONTRACT)


class TestClauseQuoteVerification:
    def clauses(self, *texts):
        return ClauseExtraction(
            clauses=[
                ExtractedClause(
                    clause_type=ClauseType.PAYMENT, clause_number="4.1", clause_text=text, description="d"
                )
                for text in texts
            ],
            missing_clause_types=[],
        )

    SOURCE = 'The Client shall pay all invoices within thirty (30) days. "Late fees" accrue at 1.5% monthly.'

    def test_verbatim_quote_passes_even_with_different_whitespace_and_case(self):
        extraction = self.clauses("the client shall pay   all invoices\nwithin thirty (30) days.")
        assert orchestrator._verify_clause_quotes(extraction, self.SOURCE) == []

    def test_smart_quotes_are_normalised(self):
        extraction = self.clauses("\u201cLate fees\u201d accrue at 1.5% monthly.")
        assert orchestrator._verify_clause_quotes(extraction, self.SOURCE) == []

    def test_paraphrase_produces_a_warning(self):
        extraction = self.clauses("Invoices must be settled within a month of receipt by the client.")
        warnings = orchestrator._verify_clause_quotes(extraction, self.SOURCE)
        assert len(warnings) == 1 and "clause 4.1" in warnings[0] and "payment" in warnings[0]

    def test_ellipsis_segments_are_checked_independently(self):
        extraction = self.clauses("The Client shall pay all invoices ... accrue at 1.5% monthly.")
        assert orchestrator._verify_clause_quotes(extraction, self.SOURCE) == []

    def test_very_short_quotes_are_not_judged(self):
        assert orchestrator._verify_clause_quotes(self.clauses("Net 30"), self.SOURCE) == []


class TestPublicErrorMessages:
    def test_provider_error_bodies_are_never_exposed(self):
        leaky = api_error(400, "API key AIzaSySECRET invalid for project 12345")
        assert "SECRET" not in g._public_message(leaky)
        assert "12345" not in g._public_message(leaky)
        assert "400" in g._public_message(leaky)

    def test_detailed_description_is_still_available_for_logs(self):
        assert "AIzaSySECRET" in g._describe(api_error(400, "API key AIzaSySECRET invalid"))

    def test_messages_cover_the_common_failures(self):
        assert "daily" in g._public_message(daily_quota_error()).lower()
        assert "rate limiting" in g._public_message(per_minute_error())
        assert "unavailable" in g._public_message(api_error(503))
        assert "timed out" in g._public_message(TimeoutError())
        assert "network" in g._public_message(ConnectionResetError()).lower()

    def test_unknown_exceptions_are_not_echoed(self):
        assert "hunter2" not in g._public_message(RuntimeError("password hunter2"))

    def test_our_own_messages_pass_through(self):
        assert g._public_message(ContractAnalysisError("All 1 analyses failed.")) == "All 1 analyses failed."

    def test_no_locale_specific_text_in_quota_messages(self):
        assert "IST" not in g._describe(daily_quota_error())


class TestEngineRegistry:
    def test_auto_selects_gemini_when_api_key_is_configured(self):
        registry = EngineRegistry.from_settings(settings(ANALYZER="auto"))
        assert registry.default_engine == "gemini"
        assert registry.resolve().name == "gemini"
        assert registry.resolve("rules").name == "rules"

    def test_auto_defaults_to_rules_without_gemini_key(self):
        registry = EngineRegistry.from_settings(
            settings(ANALYZER="auto", GEMINI_API_KEY=None, GOOGLE_API_KEY=None)
        )
        assert registry.default_engine == "rules"
        assert registry.resolve().name == "rules"
        with pytest.raises(EngineConfigurationError, match="gemini"):
            registry.resolve("gemini")

    def test_missing_key_raises_configuration_error_on_get_client(self):
        engine = g.GeminiEngine(settings(GEMINI_API_KEY=None, GOOGLE_API_KEY=None))
        with pytest.raises(EngineConfigurationError):
            engine._get_client()


class TestAnalyzeContractFlow:
    async def run(self, handler, *, types_=("risks",), **setting_overrides):
        client = fake_client(handler)
        cfg = settings(**setting_overrides)
        engine = g.GeminiEngine(cfg, client=client)
        result = await orchestrator.analyze_contract(
            "contract-1",
            CONTRACT,
            list(types_),
            engine=engine,
            max_input_chars=cfg.max_contract_chars,
        )
        return result, client.aio.models

    async def test_success_on_the_first_attempt(self):
        result, models = await self.run(scripted(response(RISKS_JSON, tokens=7)))
        assert result.status is AnalysisStatus.COMPLETE
        assert result.engine == "gemini"
        assert result.engine_version == PROMPT_VERSION
        assert result.model == "primary-model"
        assert result.risks is not None and result.risks.overall_risk_level is Severity.LOW
        assert result.usage.total_tokens == 14
        assert result.prompt_version == PROMPT_VERSION
        assert result.section_meta["risks"].engine == "gemini"
        assert result.section_meta["risks"].model == "primary-model"
        assert models.calls == ["primary-model"]

    async def test_transient_errors_are_retried(self, no_sleep):
        result, models = await self.run(
            scripted(api_error(503), api_error(500), response(RISKS_JSON))
        )
        assert result.status is AnalysisStatus.COMPLETE
        assert len(models.calls) == 3

    async def test_bad_model_output_is_retried(self, no_sleep):
        result, models = await self.run(scripted(response("garbage"), response(RISKS_JSON)))
        assert result.risks is not None and len(models.calls) == 2

    async def test_retries_are_bounded(self, no_sleep):
        with pytest.raises(ContractAnalysisError) as raised:
            await self.run(scripted(api_error(503), api_error(503), api_error(503)), GEMINI_MAX_RETRIES=2)
        assert "unavailable" in raised.value.errors_by_analysis["risks"]

    async def test_non_retryable_errors_fail_immediately(self, no_sleep):
        with pytest.raises(ContractAnalysisError):
            await self.run(scripted(api_error(400)))
        assert no_sleep == []

    async def test_per_minute_429_waits_for_the_hinted_delay(self, no_sleep):
        result, _ = await self.run(scripted(per_minute_error("7s"), response(RISKS_JSON)))
        assert result.risks is not None
        assert no_sleep == [8.0]

    async def test_daily_quota_switches_to_the_fallback_model_without_retrying(self, no_sleep):
        result, models = await self.run(
            scripted(daily_quota_error(), response(RISKS_JSON)),
            GEMINI_FALLBACK_MODEL="fallback-model",
        )
        assert models.calls == ["primary-model", "fallback-model"]
        assert result.model == "fallback-model"

    async def test_overloaded_primary_falls_back_after_its_retries(self, no_sleep):
        result, models = await self.run(
            scripted(api_error(503), api_error(503), response(RISKS_JSON)),
            GEMINI_FALLBACK_MODEL="fallback-model",
            GEMINI_MAX_RETRIES=1,
        )
        assert models.calls == ["primary-model", "primary-model", "fallback-model"]
        assert result.status is AnalysisStatus.COMPLETE

    async def test_a_bad_request_does_not_trigger_the_fallback(self, no_sleep):
        with pytest.raises(ContractAnalysisError):
            await self.run(scripted(api_error(400)), GEMINI_FALLBACK_MODEL="fallback-model")

    async def test_failure_without_a_fallback_reports_a_safe_message(self, no_sleep):
        with pytest.raises(ContractAnalysisError) as raised:
            await self.run(scripted(daily_quota_error()))
        assert "daily" in raised.value.errors_by_analysis["risks"].lower()
        assert "FreeTier" not in raised.value.errors_by_analysis["risks"]

    async def test_partial_results_when_only_some_analyses_fail(self, no_sleep):
        def handler(model, contents, config):
            if config.response_schema is LLMRiskAssessment:
                return response(RISKS_JSON)
            return api_error(400, "secret provider detail")

        result, _ = await self.run(handler, types_=("risks", "general"))
        assert result.status is AnalysisStatus.PARTIAL
        assert result.risks is not None and result.general is None
        assert set(result.errors) == {"general"}
        assert "secret" not in result.errors["general"]
        assert set(result.section_meta) == {"risks"}

    async def test_invalid_input_never_reaches_the_model(self):
        client = fake_client(scripted())
        engine = g.GeminiEngine(settings(), client=client)
        with pytest.raises(InvalidContractInput):
            await orchestrator.analyze_contract("c", "short", engine=engine)
        assert client.aio.models.calls == []

    async def test_unknown_analysis_type_is_rejected(self):
        client = fake_client(scripted())
        engine = g.GeminiEngine(settings(), client=client)
        with pytest.raises(ValueError):
            await orchestrator.analyze_contract("c", CONTRACT, ["nope"], engine=engine)
        assert client.aio.models.calls == []

    async def test_no_types_means_all_four_analyses(self):
        def handler(model, contents, config):
            return api_error(400)

        client = fake_client(handler)
        engine = g.GeminiEngine(settings(), client=client)
        with pytest.raises(ContractAnalysisError):
            await orchestrator.analyze_contract("c", CONTRACT, None, engine=engine)
        assert len(client.aio.models.calls) == 4

    async def test_duplicate_types_are_only_run_once(self):
        _, models = await self.run(scripted(response(RISKS_JSON)), types_=("risks", AnalysisType.RISKS))
        assert len(models.calls) == 1

    async def test_the_perspective_reaches_the_prompt(self):
        seen = []

        def handler(model, contents, config):
            seen.append(contents)
            return response(RISKS_JSON)

        client = fake_client(handler)
        engine = g.GeminiEngine(settings(), client=client)
        await orchestrator.analyze_contract(
            "c", CONTRACT, ["risks"], perspective="the Client", engine=engine
        )
        assert "the Client" in seen[0]
