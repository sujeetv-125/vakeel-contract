"""Tests for Step 2: RulesEngine scan caching/dedup, OpenAI-compat parity, proxy limits."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import Settings
from app.middleware import MaxBodySizeMiddleware
from app.service.engines.openai_compat import OpenAICompatAnalyzer, _parse_retry_after
from app.service.engines.rules import RulesEngine, _CONTRACT_TYPE_SCORES
from app.service.errors import InvalidContractInput
from app.service.orchestrator import analyze_contract
from app.service.schemas import AnalysisType


SAMPLE_TEXT = (
    "MASTER SERVICES AGREEMENT\n\n"
    "This Master Services Agreement is entered into on 15 January 2026 between "
    'Acme Technologies Pvt. Ltd. (the "Client") and Beta Digital Solutions LLP (the "Vendor").\n\n'
    "1. Payment Terms\n"
    "The Client shall pay INR 5,00,000 within 30 days of invoice receipt.\n\n"
    "2. Termination\n"
    "Either party may terminate this Agreement upon 30 days prior written notice.\n"
)


class TestRulesEngineHardening:
    def test_contract_type_scores_has_no_duplicate_labels(self):
        labels = [label for label, _ in _CONTRACT_TYPE_SCORES]
        assert len(labels) == len(set(labels))

    async def test_full_four_section_analysis_scans_document_only_once(self, monkeypatch):
        engine = RulesEngine()
        scan_calls = 0
        original_scan = engine._scan

        def counting_scan(text: str, perspective: str | None):
            nonlocal scan_calls
            scan_calls += 1
            return original_scan(text, perspective)

        monkeypatch.setattr(engine, "_scan", counting_scan)

        result = await analyze_contract("cache-test", SAMPLE_TEXT, engine=engine)
        assert result.status.value == "complete"
        assert result.general is not None
        assert result.clauses is not None
        assert result.risks is not None
        assert result.summary is not None
        assert scan_calls == 1


class TestOpenAICompatParity:
    def _settings(self, **overrides) -> Settings:
        values = {
            "MONGODB_URI": "mongodb://localhost:27017",
            "OPENAI_COMPAT_BASE_URL": "http://localhost:11434/v1",
            "OPENAI_COMPAT_MODEL": "llama3.2",
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    def test_parse_retry_after_handles_numeric_and_http_date(self):
        assert _parse_retry_after("12.5") == 12.5
        assert _parse_retry_after("-3") == 0.0
        assert _parse_retry_after("not-a-date") is None

        future = datetime.now(timezone.utc) + timedelta(seconds=45)
        parsed = _parse_retry_after(format_datetime(future, usegmt=True))
        assert parsed is not None
        assert 30.0 <= parsed <= 50.0

    def test_validate_text_enforces_openai_compat_tpm(self):
        analyzer = OpenAICompatAnalyzer(self._settings(OPENAI_COMPAT_TPM=1_500))
        with pytest.raises(InvalidContractInput, match="OPENAI_COMPAT_TPM"):
            analyzer.validate_text("A" * 10_000)

    async def test_json_schema_mode_falls_back_to_json_object_on_400(self):
        seen_formats: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            fmt = payload["response_format"]["type"]
            seen_formats.append(fmt)
            if fmt == "json_schema":
                return httpx.Response(400, json={"error": "json_schema unsupported"})
            return httpx.Response(
                200,
                json={
                    "model": "llama3.2",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "risks": [],
                                        "overall_risk_level": "low",
                                        "overall_rationale": "Clean contract.",
                                    }
                                )
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                },
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            analyzer = OpenAICompatAnalyzer(
                self._settings(OPENAI_COMPAT_RESPONSE_FORMAT="json_schema"),
                client=http_client,
                owns_client=False,
            )
            result = await analyzer.run_section(AnalysisType.RISKS, SAMPLE_TEXT, None)

        assert seen_formats == ["json_schema", "json_object"]
        assert result.model == "llama3.2"
        assert result.usage is not None and result.usage.total_tokens == 30


class TestMiddlewareAndProxyRateLimit:
    def test_max_body_size_normalizes_trailing_slash(self):
        mini = FastAPI()
        mini.add_middleware(
            MaxBodySizeMiddleware,
            default_limit=20,
            path_limits={"/contracts/upload": 200},
        )

        @mini.post("/contracts/upload/")
        async def upload_with_slash():
            return {"ok": True}

        with TestClient(mini) as tc:
            resp = tc.post("/contracts/upload/", content=b"x" * 100)
        assert resp.status_code == 200

    async def test_trusted_proxy_headers_isolate_rate_limits_by_forwarded_ip(
        self, client, configure
    ):
        configure(
            AUTH_ENABLED=False,
            TRUST_PROXY_HEADERS=True,
            RATE_LIMIT_PER_MINUTE=1,
        )
        first = await client.get(
            "/contracts/",
            headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"},
        )
        second_same_ip = await client.get(
            "/contracts/",
            headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"},
        )
        other_ip = await client.get(
            "/contracts/",
            headers={"X-Forwarded-For": "198.51.100.7, 10.0.0.1"},
        )
        assert first.status_code == 200
        assert second_same_ip.status_code == 429
        assert other_ip.status_code == 200
