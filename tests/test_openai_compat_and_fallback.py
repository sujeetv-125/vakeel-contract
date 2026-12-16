"""Tests for OpenAICompatAnalyzer, per-section rules fallback, and engine contracts."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from google.genai import types as genai_types
from pydantic import ValidationError

from app.config import Settings
from app.main import app as fastapi_app
from app.service import orchestrator
from app.service.engines import gemini as gemini_mod
from app.service.engines import openai_compat as compat_mod
from app.service.engines.openai_compat import OpenAICompatAnalyzer
from app.service.engines.registry import EngineRegistry
from app.service.engines.rules import RULES_ENGINE_WARNING, RulesEngine
from app.service.errors import ContractAnalysisError, EngineConfigurationError
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ClauseType,
    ContractSummary,
    GeneralAnalysis,
    LLMClauseExtraction,
    LLMExtractedClause,
    LLMGeneralAnalysis,
    LLMRiskAssessment,
    RiskAssessment,
    Severity,
)
from tests.conftest import add_contract


FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SAMPLE_CONTRACT = (FIXTURES_DIR / "sample_in_services.txt").read_text(encoding="utf-8")

SAMPLE_GENERAL_JSON = LLMGeneralAnalysis(
    contract_type="Master Services Agreement",
    plain_language_summary="Services agreement between Acme and Beta.",
).model_dump_json()

SAMPLE_CLAUSES_JSON = LLMClauseExtraction(
    clauses=[
        LLMExtractedClause(
            clause_type=ClauseType.PAYMENT,
            clause_number="1",
            clause_text="The Client shall pay INR 5,00,000 within 30 days of invoice receipt.",
            description="Payment schedule.",
        )
    ],
    missing_clause_types=[ClauseType.FORCE_MAJEURE],
).model_dump_json()

SAMPLE_RISKS_JSON = LLMRiskAssessment(
    risks=[],
    overall_risk_level=Severity.LOW,
    overall_rationale="Mock LLM risk assessment.",
).model_dump_json()

SAMPLE_SUMMARY_JSON = ContractSummary(
    overview="Services agreement overview.",
).model_dump_json()


def compat_settings(**overrides) -> Settings:
    values: dict[str, object] = {
        "MONGODB_URI": "mongodb://localhost:27017",
        "OPENAI_COMPAT_BASE_URL": "https://llm.example.test/v1",
        "OPENAI_COMPAT_MODEL": "llama3.1:8b",
        "OPENAI_COMPAT_API_KEY": "server-secret-key",
        "OPENAI_COMPAT_MAX_RETRIES": 2,
        "OPENAI_COMPAT_RETRY_BASE_DELAY": 0.0,
        "FALLBACK_TO_RULES": True,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def chat_completion(
    content: str,
    *,
    finish_reason: str = "stop",
    model: str = "llama3.1:8b",
    prompt_tokens: int = 12,
    completion_tokens: int = 8,
) -> dict:
    return {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def no_sleep(monkeypatch):
    delays: list[float] = []

    async def fake_sleep(delay, *args):
        delays.append(delay)

    monkeypatch.setattr(compat_mod.asyncio, "sleep", fake_sleep)
    return delays


class TestOpenAICompatConfiguration:
    def test_rejects_non_http_base_url(self):
        with pytest.raises(ValidationError, match="http://"):
            compat_settings(OPENAI_COMPAT_BASE_URL="file:///etc/passwd")

    def test_requires_base_url_and_model(self):
        cfg = Settings(_env_file=None, MONGODB_URI="mongodb://localhost:27017")
        with pytest.raises(EngineConfigurationError):
            OpenAICompatAnalyzer(cfg)

    def test_registry_auto_selects_openai_compat_when_gemini_key_absent(self):
        cfg = compat_settings(ANALYZER="auto", GEMINI_API_KEY=None, GOOGLE_API_KEY=None)
        registry = EngineRegistry.from_settings(cfg)
        assert registry.default_engine == "openai_compat"
        assert set(registry.available_engines) == {"hybrid","openai_compat", "rules"}


class TestOpenAICompatAnalyzer:
    async def test_parses_valid_and_fenced_json_and_tracks_usage(self):
        seen_headers: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(dict(request.headers))
            assert str(request.url) == "https://llm.example.test/v1/chat/completions"
            fenced = f"```json\n{SAMPLE_RISKS_JSON}\n```"
            return httpx.Response(200, json=chat_completion(fenced))

        async with mock_client(handler) as client:
            engine = OpenAICompatAnalyzer(compat_settings(), client=client, owns_client=False)
            result = await orchestrator.analyze_contract(
                "c1", SAMPLE_CONTRACT, [AnalysisType.RISKS], engine=engine
            )

        assert result.status is AnalysisStatus.COMPLETE
        assert result.engine == "openai_compat"
        assert result.model == "llama3.1:8b"
        assert result.risks is not None and result.risks.overall_risk_level is Severity.LOW
        assert result.usage.total_tokens == 20
        assert seen_headers[0]["authorization"] == "Bearer server-secret-key"

    async def test_retries_on_validation_error_and_transient_http_errors(self, no_sleep):
        responses = [
            httpx.Response(503, text="overloaded"),
            httpx.Response(429, headers={"Retry-After": "4"}, text="rate limited"),
            httpx.Response(200, json=chat_completion('{"bad": true}')),
            httpx.Response(200, json=chat_completion(SAMPLE_RISKS_JSON)),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            return responses.pop(0)

        async with mock_client(handler) as client:
            engine = OpenAICompatAnalyzer(
                compat_settings(OPENAI_COMPAT_MAX_RETRIES=3),
                client=client,
                owns_client=False,
            )
            result = await orchestrator.analyze_contract(
                "c1", SAMPLE_CONTRACT, [AnalysisType.RISKS], engine=engine
            )

        assert result.risks is not None
        assert len(no_sleep) == 3
        assert no_sleep[1] == 4.5

    async def test_non_retryable_client_error_fails_without_leaking_body(self, no_sleep):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text="invalid key sk-SUPER-SECRET-999")

        async with mock_client(handler) as client:
            engine = OpenAICompatAnalyzer(compat_settings(), client=client, owns_client=False)
            with pytest.raises(ContractAnalysisError) as raised:
                await orchestrator.analyze_contract(
                    "c1", SAMPLE_CONTRACT, [AnalysisType.RISKS], engine=engine
                )

        assert no_sleep == []
        msg = raised.value.errors_by_analysis["risks"]
        assert "SUPER-SECRET" not in msg
        assert "401" in msg

    async def test_length_and_content_filter_are_not_retried(self, no_sleep):
        for finish in ("length", "content_filter"):
            def handler(request: httpx.Request, f=finish) -> httpx.Response:
                return httpx.Response(200, json=chat_completion("{", finish_reason=f))

            async with mock_client(handler) as client:
                engine = OpenAICompatAnalyzer(compat_settings(), client=client, owns_client=False)
                with pytest.raises(ContractAnalysisError):
                    await orchestrator.analyze_contract(
                        "c1", SAMPLE_CONTRACT, [AnalysisType.RISKS], engine=engine
                    )
        assert no_sleep == []

    async def test_per_request_api_key_is_memory_only_and_never_persisted(
        self, client, db, configure
    ):
        configure(
            GEMINI_API_KEY=None,
            GOOGLE_API_KEY=None,
            ANALYZER="openai_compat",
            OPENAI_COMPAT_BASE_URL="https://llm.example.test/v1",
            OPENAI_COMPAT_MODEL="llama3.1:8b",
            OPENAI_COMPAT_API_KEY=None,
            FALLBACK_TO_RULES=False,
        )
        seen_auth: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_auth.append(request.headers.get("authorization"))
            return httpx.Response(200, json=chat_completion(SAMPLE_RISKS_JSON))

        engine = fastapi_app.state.engine_registry._engines["openai_compat"]
        engine._client = mock_client(handler)
        engine._owns_client = True

        contract_id = add_contract(db, text=SAMPLE_CONTRACT)
        response = await client.post(
            f"/analysis/analyze/{contract_id}?types=risks",
            headers={"X-LLM-API-Key": "ephemeral-user-key-xyz"},
        )
        await engine.aclose()

        assert response.status_code == 200
        assert seen_auth == ["Bearer ephemeral-user-key-xyz"]
        assert engine._effective_api_key() is None
        assert "ephemeral-user-key-xyz" not in response.text
        assert "ephemeral-user-key-xyz" not in json.dumps(db.analysis.documents, default=str)


class TestPerSectionRulesFallback:
    async def test_failed_llm_section_falls_back_to_rules_with_provenance(self, no_sleep):
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            user_prompt = payload["messages"][1]["content"]
            if "Assess the risks" in user_prompt:
                return httpx.Response(200, json=chat_completion(SAMPLE_RISKS_JSON))
            return httpx.Response(503, text="quota exhausted")

        async with mock_client(handler) as client:
            primary = OpenAICompatAnalyzer(
                compat_settings(OPENAI_COMPAT_MAX_RETRIES=0),
                client=client,
                owns_client=False,
            )
            result = await orchestrator.analyze_contract(
                "c-fb",
                SAMPLE_CONTRACT,
                [AnalysisType.RISKS, AnalysisType.CLAUSES],
                engine=primary,
                fallback_engine=RulesEngine(),
            )

        assert result.status is AnalysisStatus.PARTIAL
        assert result.errors == {}
        assert result.risks is not None and result.clauses is not None
        assert result.section_meta["risks"].engine == "openai_compat"
        assert result.section_meta["clauses"].engine == "rules"
        assert result.section_meta["clauses"].model == "rules"
        assert any("clauses" in w and "rules" in w for w in result.warnings)
        assert RULES_ENGINE_WARNING in result.warnings

    async def test_http_endpoint_degrades_failed_section_to_rules_when_enabled(
        self, client, db, configure
    ):
        configure(
            GEMINI_API_KEY=None,
            GOOGLE_API_KEY=None,
            ANALYZER="openai_compat",
            OPENAI_COMPAT_BASE_URL="https://llm.example.test/v1",
            OPENAI_COMPAT_MODEL="llama3.1:8b",
            OPENAI_COMPAT_MAX_RETRIES=0,
            FALLBACK_TO_RULES=True,
        )

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            user_prompt = payload["messages"][1]["content"]
            if "Assess the risks" in user_prompt:
                return httpx.Response(200, json=chat_completion(SAMPLE_RISKS_JSON))
            return httpx.Response(429, text="daily quota hit")

        engine = fastapi_app.state.engine_registry._engines["openai_compat"]
        engine._client = mock_client(handler)
        engine._owns_client = True

        contract_id = add_contract(db, text=SAMPLE_CONTRACT)
        response = await client.post(
            f"/analysis/analyze/{contract_id}?types=risks&types=clauses"
        )
        await engine.aclose()

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "partial"
        assert body["section_meta"]["risks"]["engine"] == "openai_compat"
        assert body["section_meta"]["clauses"]["engine"] == "rules"
        assert body["clauses"]["clauses"]
        assert any("fell back to rules" in w for w in body["warnings"])


class TestAllEnginesSchemaContract:
    @pytest.mark.parametrize("engine_kind", ["rules", "gemini", "openai_compat"])
    async def test_every_engine_produces_valid_models_for_all_four_sections(
        self, engine_kind: str
    ):
        if engine_kind == "rules":
            engine = RulesEngine()
            result = await orchestrator.analyze_contract(
                "contract-all", SAMPLE_CONTRACT, list(AnalysisType), engine=engine
            )
        elif engine_kind == "gemini":
            by_schema = {
                LLMGeneralAnalysis: SAMPLE_GENERAL_JSON,
                LLMClauseExtraction: SAMPLE_CLAUSES_JSON,
                LLMRiskAssessment: SAMPLE_RISKS_JSON,
                ContractSummary: SAMPLE_SUMMARY_JSON,
            }

            class FakeModels:
                async def generate_content(self, *, model, contents, config):
                    text = by_schema[config.response_schema]
                    return genai_types.GenerateContentResponse(
                        candidates=[
                            genai_types.Candidate(
                                finish_reason=genai_types.FinishReason.STOP,
                                content=genai_types.Content(
                                    role="model",
                                    parts=[genai_types.Part(text=text)],
                                ),
                            )
                        ],
                    )

            fake_client = SimpleNamespace(aio=SimpleNamespace(models=FakeModels()))
            cfg = Settings(
                _env_file=None,
                MONGODB_URI="mongodb://localhost:27017",
                GEMINI_API_KEY="test-key",
                GEMINI_RPM=0,
                GEMINI_TPM=0,
            )
            engine = gemini_mod.GeminiEngine(cfg, client=fake_client)
            result = await orchestrator.analyze_contract(
                "contract-all", SAMPLE_CONTRACT, list(AnalysisType), engine=engine
            )
        else:
            def handler(request: httpx.Request) -> httpx.Response:
                prompt = json.loads(request.content.decode("utf-8"))["messages"][1]["content"]
                if "general-purpose analysis" in prompt:
                    body = SAMPLE_GENERAL_JSON
                elif "Extract specific clauses" in prompt:
                    body = SAMPLE_CLAUSES_JSON
                elif "Assess the risks" in prompt:
                    body = SAMPLE_RISKS_JSON
                else:
                    body = SAMPLE_SUMMARY_JSON
                return httpx.Response(200, json=chat_completion(body))

            async with mock_client(handler) as http_client:
                engine = OpenAICompatAnalyzer(
                    compat_settings(), client=http_client, owns_client=False
                )
                result = await orchestrator.analyze_contract(
                    "contract-all", SAMPLE_CONTRACT, list(AnalysisType), engine=engine
                )

        assert result.status is AnalysisStatus.COMPLETE
        assert result.engine == engine_kind
        assert isinstance(result.general, GeneralAnalysis)
        assert isinstance(result.clauses, ClauseExtraction)
        assert isinstance(result.risks, RiskAssessment)
        assert isinstance(result.summary, ContractSummary)
        assert set(result.section_meta) == {"general", "clauses", "risks", "summary"}
        assert all(meta.engine == engine_kind for meta in result.section_meta.values())
