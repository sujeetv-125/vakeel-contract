"""Regression tests for Phase 2 hardening, workspace isolation, and frontend APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI, Request

import app.middleware as middleware_module
from app.config import Settings
from app.middleware import MaxBodySizeMiddleware
from app.models import AnalysisPublic
from app.ratelimit import SlidingWindowRateLimiter
from app.service.engines.base import SectionResult
from app.service.engines.gemini import GeminiEngine
from app.service.engines.hybrid import HybridEngine
from app.service.engines.rules import RulesEngine
from app.service.orchestrator import analyze_contract
from app.service.report_exporter import render_markdown_report
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ContractSummary,
    GeneralAnalysis,
    KeyTerm,
    Risk,
    RiskAssessment,
    RiskCategory,
    Severity,
)
from tests.conftest import API_KEY_A, add_contract


@pytest.mark.asyncio
async def test_lease_shell_returns_404_on_get_and_export(client, db):
    cid = add_contract(db)
    db.analysis.documents.append(
        {
            "contract_id": cid,
            "analysis_run_id": "run-in-flight",
            "analysis_fence": 1,
            "analysis_lease_expires_at": datetime.now(timezone.utc) + timedelta(seconds=60),
        }
    )

    resp_get = await client.get(f"/analysis/{cid}")
    resp_export = await client.get(f"/analysis/{cid}/export")

    assert resp_get.status_code == 404
    assert resp_export.status_code == 404


@pytest.mark.asyncio
async def test_failed_first_run_shell_returns_404_on_get(client, db):
    cid = add_contract(db)
    db.analysis.documents.append(
        {
            "contract_id": cid,
            "analysis_fence": 1,
            "last_failure": {
                "message": "Provider failed.",
                "errors": {"risks": "timeout"},
                "occurred_at": datetime.now(timezone.utc),
            },
        }
    )

    resp = await client.get(f"/analysis/{cid}")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_capabilities_endpoint_lists_engines_and_rule_packs(client, configure):
    configure(ANALYZER="rules", GEMINI_API_KEY=None)

    resp = await client.get("/capabilities")
    assert resp.status_code == 200
    body = resp.json()
    assert body["default_engine"] == "rules"
    assert "rules" in body["available_engines"]
    assert any(pack.startswith("core:") for pack in body["rule_packs"])
    assert any(pack.startswith("in:") for pack in body["rule_packs"])
    assert ".pdf" in body["allowed_extensions"]
    assert ".docx" in body["allowed_extensions"]


@pytest.mark.asyncio
async def test_contract_content_endpoint_returns_text_and_page_offsets(client, db):
    sample_text = "1. Payment Terms\nClient shall pay INR 5,00,000 within 30 days."
    cid = add_contract(
        db,
        filename="service.pdf",
        text=sample_text,
        page_offsets=[{"page": 1, "start": 0, "end": len(sample_text)}],
    )

    resp = await client.get(f"/contracts/{cid}/content")
    assert resp.status_code == 200
    body = resp.json()
    assert body["contract_id"] == cid
    assert body["filename"] == "service.pdf"
    assert body["text_content"] == sample_text
    assert body["char_count"] == len(sample_text)
    assert body["page_offsets"] == [{"page": 1, "start": 0, "end": len(sample_text)}]


@pytest.mark.asyncio
async def test_samples_list_and_workspace_isolated_import(client, configure):
    configure(AUTH_ENABLED=False, WORKSPACE_ISOLATION_ENABLED=True, ANALYZER="rules")

    list_resp = await client.get("/samples/")
    assert list_resp.status_code == 200
    ids = {item["id"] for item in list_resp.json()["samples"]}
    assert {"indian-msa", "indian-employment", "mutual-nda"}.issubset(ids)

    ws_a = {"X-Workspace-ID": "workspace-alpha-0001"}
    ws_b = {"X-Workspace-ID": "workspace-bravo-0002"}

    imp_a = await client.post("/samples/indian-msa/import", headers=ws_a)
    assert imp_a.status_code == 200
    cid_a = imp_a.json()["contract_id"]
    assert imp_a.json()["duplicate"] is False

    # Same workspace deduplicates cleanly
    imp_a_dup = await client.post("/samples/indian-msa/import", headers=ws_a)
    assert imp_a_dup.status_code == 200
    assert imp_a_dup.json()["duplicate"] is True
    assert imp_a_dup.json()["contract_id"] == cid_a

    # Different workspace gets its own isolated contract and cannot read workspace A
    imp_b = await client.post("/samples/indian-msa/import", headers=ws_b)
    assert imp_b.status_code == 200
    assert imp_b.json()["duplicate"] is False
    assert imp_b.json()["contract_id"] != cid_a

    cross_read = await client.get(f"/contracts/{cid_a}/content", headers=ws_b)
    assert cross_read.status_code == 404

    invalid_ws = await client.get("/contracts/", headers={"X-Workspace-ID": "short!"})
    assert invalid_ws.status_code == 400

    missing_sample = await client.post("/samples/does-not-exist/import", headers=ws_a)
    assert missing_sample.status_code == 404


@pytest.mark.asyncio
async def test_workspace_rate_limit_cannot_be_bypassed_by_rotating_header(client, configure):
    configure(
        AUTH_ENABLED=False,
        WORKSPACE_ISOLATION_ENABLED=True,
        RATE_LIMIT_PER_MINUTE=2,
    )

    r1 = await client.get("/contracts/", headers={"X-Workspace-ID": "workspace-rot-00001"})
    r2 = await client.get("/contracts/", headers={"X-Workspace-ID": "workspace-rot-00002"})
    r3 = await client.get("/contracts/", headers={"X-Workspace-ID": "workspace-rot-00003"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429


@pytest.mark.asyncio
async def test_metrics_requires_api_key_when_auth_enabled(client, configure):
    configure(AUTH_ENABLED=True, API_KEYS=API_KEY_A, METRICS_REQUIRE_AUTH=True)

    unauth = await client.get("/metrics")
    assert unauth.status_code == 401

    authed = await client.get("/metrics", headers={"X-API-Key": API_KEY_A})
    assert authed.status_code == 200
    assert "vakeel_http_requests_total" in authed.text


@pytest.mark.asyncio
async def test_dynamic_cors_exposes_request_id_and_content_disposition(
    client, configure, monkeypatch
):
    settings = configure(CORS_ORIGINS="https://vakeel-demo.example.com")
    monkeypatch.setattr(middleware_module, "get_settings", lambda: settings)

    resp = await client.options(
        "/capabilities",
        headers={
            "Origin": "https://vakeel-demo.example.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Workspace-ID",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://vakeel-demo.example.com"

    get_resp = await client.get(
        "/capabilities",
        headers={"Origin": "https://vakeel-demo.example.com"},
    )
    exposed = get_resp.headers.get("access-control-expose-headers", "")
    assert "X-Request-ID" in exposed
    assert "Content-Disposition" in exposed


def test_gemini_thinking_level_validation_and_with_api_key():
    with pytest.raises(ValueError, match="MINIMAL"):
        Settings(
            _env_file=None,
            MONGODB_URI="mongodb://localhost:27017",
            GEMINI_MODEL="gemini-3.8-flash",
            GEMINI_THINKING_LEVEL="minimal",
        )

    settings = Settings(
        _env_file=None,
        MONGODB_URI="mongodb://localhost:27017",
        GEMINI_API_KEY="server-key-0123456789",
        GEMINI_THINKING_LEVEL="low",
    )
    assert settings.gemini_thinking_level == "LOW"

    base_engine = GeminiEngine(settings)
    scoped = base_engine.with_api_key("caller-byok-key-987654")
    assert scoped is not base_engine
    assert base_engine._effective_api_key() == "server-key-0123456789"
    assert scoped._effective_api_key() == "caller-byok-key-987654"


@pytest.mark.asyncio
async def test_hybrid_engine_for_run_screens_once_across_all_sections():
    rules = RulesEngine()
    screen_calls = 0

    class CountingRules:
        name = rules.name
        version = rules.version

        async def run_section(self, kind, text, perspective):
            nonlocal screen_calls
            screen_calls += 1
            return await rules.run_section(kind, text, perspective)

    class StubLLM:
        name = "gemini"
        version = "stub-1"

        async def run_section(self, kind, text, perspective, rule_hints=None):
            if kind is AnalysisType.GENERAL:
                val = GeneralAnalysis(plain_language_summary="Summary.")
            elif kind is AnalysisType.CLAUSES:
                val = ClauseExtraction(clauses=[], missing_clause_types=[])
            elif kind is AnalysisType.RISKS:
                val = RiskAssessment(
                    risks=[],
                    overall_risk_level=Severity.LOW,
                    overall_rationale="Low risk.",
                )
            else:
                val = ContractSummary(overview="Overview.")
            return SectionResult(value=val, usage=None, model="stub-llm")

    hybrid = HybridEngine(rules_engine=CountingRules(), llm_engine=StubLLM())
    text = (
        "MASTER SERVICES AGREEMENT between Acme Ltd and Beta LLP. "
        "1. Payment: Client shall pay INR 5,00,000 within 30 days plus GST."
    )
    result = await analyze_contract("c1", text, list(AnalysisType), engine=hybrid)
    assert result.status is AnalysisStatus.COMPLETE
    # 1 clauses + 1 risks call total (cached across all 4 concurrent sections)
    assert screen_calls == 2


@pytest.mark.asyncio
async def test_compare_runs_diffs_llm_runs_without_rule_ids(client, db):
    cid = add_contract(db)
    now = datetime.now(timezone.utc)
    db.analysis_runs.documents.extend(
        [
            {
                "run_id": "run-client",
                "contract_id": cid,
                "engine": "gemini",
                "model": "gemini-3.8-flash",
                "perspective": "the Client",
                "status": "complete",
                "analyzed_at": now,
                "duration_seconds": 1.2,
                "requested_sections": ["risks"],
                "risks": RiskAssessment(
                    overall_risk_level=Severity.MEDIUM,
                    overall_rationale="Moderate exposure.",
                    risks=[
                        Risk(
                            category=RiskCategory.OPERATIONAL,
                            severity=Severity.MEDIUM,
                            description="Weak SLA remedies for downtime.",
                            explanation="No service credits.",
                            mitigation="Add SLA credits.",
                        )
                    ],
                ).model_dump(mode="json"),
            },
            {
                "run_id": "run-vendor",
                "contract_id": cid,
                "engine": "gemini",
                "model": "gemini-3.8-flash",
                "perspective": "the Vendor",
                "status": "complete",
                "analyzed_at": now + timedelta(seconds=10),
                "duration_seconds": 1.3,
                "requested_sections": ["risks"],
                "risks": RiskAssessment(
                    overall_risk_level=Severity.HIGH,
                    overall_rationale="High financial exposure.",
                    risks=[
                        Risk(
                            category=RiskCategory.FINANCIAL,
                            severity=Severity.HIGH,
                            description="Uncapped indemnity exposure.",
                            explanation="No aggregate cap.",
                            mitigation="Cap at 12 months fees.",
                        )
                    ],
                ).model_dump(mode="json"),
            },
        ]
    )

    resp = await client.get(f"/analysis/{cid}/compare?run_a=run-client&run_b=run-vendor")
    assert resp.status_code == 200
    body = resp.json()
    assert body["risk_categories_a"] == {"operational": 1}
    assert body["risk_categories_b"] == {"financial": 1}
    assert body["risk_descriptions_only_in_a"] == ["Weak SLA remedies for downtime."]
    assert body["risk_descriptions_only_in_b"] == ["Uncapped indemnity exposure."]


def test_rate_limiter_enforces_hard_max_keys_cap():
    limiter = SlidingWindowRateLimiter(max_keys=5)
    for idx in range(20):
        assert limiter.check(f"key-{idx}", limit=10, window_seconds=60.0, now=100.0) == 0.0
    assert len(limiter._events) <= 5


def test_markdown_report_escapes_table_pipes_and_newlines():
    analysis = AnalysisPublic(
        contract_id="abc123",
        status=AnalysisStatus.COMPLETE,
        engine="rules",
        model="rules",
        general=GeneralAnalysis(
            plain_language_summary="Summary.",
            key_terms=[
                KeyTerm(term="Fee | Schedule", details="Line 1\nLine 2 | GST", clause_reference="1|a")
            ],
        ),
    )
    md = render_markdown_report(analysis, filename="msa | draft.txt")
    assert "msa \\| draft.txt" in md
    assert "| Fee \\| Schedule | Line 1 Line 2 \\| GST | `1\\|a` |" in md


@pytest.mark.asyncio
async def test_max_body_size_middleware_handles_chunked_streaming_413():
    mini_app = FastAPI()
    mini_app.add_middleware(MaxBodySizeMiddleware, default_limit=16)

    @mini_app.post("/echo")
    async def echo(request: Request):
        data = await request.body()
        return {"size": len(data)}

    async def chunked_stream():
        yield b"0123456789"
        yield b"abcdefghij"  # 20 bytes > 16-byte limit

    transport = httpx.ASGITransport(app=mini_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        resp = await http_client.post("/echo", content=chunked_stream())

    assert resp.status_code == 413
    assert "exceeds 16 bytes" in resp.json()["detail"]

def test_universal_byok_resolves_on_rules_only_server_and_blocks_ssrf():
    from app.service.engines.registry import EngineRegistry
    from app.service.errors import EngineConfigurationError

    settings = Settings(
        _env_file=None,
        MONGODB_URI="mongodb://localhost:27017",
        ANALYZER="rules",
        GEMINI_API_KEY=None,
        OPENAI_COMPAT_BASE_URL=None,
        OPENAI_COMPAT_MODEL=None,
    )
    registry = EngineRegistry.from_settings(settings)
    assert registry.available_engines == ("rules",)

    # Dynamic Gemini & Hybrid work with caller-supplied key even on rules-only server
    gem = registry.resolve("gemini", api_key="byok-gemini-key", model="gemini-2.5-flash")
    assert gem.name == "gemini"
    assert getattr(gem, "is_ephemeral", False) is True

    hyb = registry.resolve("hybrid", api_key="byok-gemini-key", model="gemini-2.5-flash")
    assert hyb.name == "hybrid"
    assert getattr(hyb, "is_ephemeral", False) is True

    # Trusted HTTPS OpenAI-compatible provider resolves cleanly
    oai = registry.resolve(
        "openai_compat",
        api_key="byok-groq-key",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
    )
    assert oai.name == "openai_compat"
    assert getattr(oai, "is_ephemeral", False) is True

    # SSRF attempts are rejected immediately
    for bad_url in (
        "http://127.0.0.1:8000/v1",
        "http://169.254.169.254/latest/meta-data",
        "https://evil.example.com/v1",
    ):
        with pytest.raises(EngineConfigurationError):
            registry.resolve(
                "openai_compat",
                api_key="byok-key",
                base_url=bad_url,
                model="gpt-4o-mini",
            )

def test_gemini_log_secret_scrubber_redacts_tokens_and_query_keys():
    from app.service.engines.gemini import scrub_log_secrets

    raw = (
        "Upstream error https://generativelanguage.googleapis.com/v1?key=AIzaSyDummySecretValue123456 "
        "Authorization: Bearer sk-proj-9876543210abcdef gsk_abcdefghijklmnop"
    )
    redacted = scrub_log_secrets(raw)
    assert "AIzaSyDummySecretValue123456" not in redacted
    assert "sk-proj-9876543210abcdef" not in redacted
    assert "gsk_abcdefghijklmnop" not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.asyncio
async def test_sensitive_routes_emit_cache_control_no_store(client, db):
    cid = add_contract(db)
    resp = await client.get(f"/contracts/{cid}")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"

    status_resp = await client.get(f"/analysis/{cid}/status")
    assert status_resp.status_code == 200
    assert status_resp.headers.get("cache-control") == "no-store"
