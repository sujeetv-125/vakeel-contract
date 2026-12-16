"""Tests for HybridEngine, prompt rule_hints, and the expanded evaluation benchmark."""

from __future__ import annotations

import json

from app.config import Settings
from app.service.engines.base import SectionResult
from app.service.engines.hybrid import HybridEngine
from app.service.engines.registry import EngineRegistry
from app.service.engines.rules import RulesEngine
from app.service.orchestrator import analyze_contract
from app.service.prompt import build_prompt
from app.service.schemas import (
    AnalysisType,
    ClauseExtraction,
    ClauseType,
    ContractSummary,
    ExtractedClause,
    GeneralAnalysis,
    Risk,
    RiskAssessment,
    RiskCategory,
    Severity,
    UsageStats,
)
from scripts.evaluate import (
    BENCHMARK_DATASET,
    evaluate_engine,
    format_markdown_table,
    format_operational_summary,
)


INDIAN_MSA = (
    "MASTER SERVICES AGREEMENT\n\n"
    "This Master Services Agreement is entered into on 15 January 2026 between "
    'Acme Technologies Pvt. Ltd. (the "Client") and Beta Digital Solutions LLP (the "Vendor") '
    "in Bengaluru, India.\n\n"
    "1. Payment Terms\n"
    "The Client shall pay INR 5,00,000 within 30 days of invoice receipt. Applicable GST shall be charged extra.\n\n"
    "2. Termination\n"
    "The Client may terminate this Agreement at any time at its sole discretion without cause or notice.\n\n"
    "3. Non-Compete\n"
    "The Vendor shall not compete in any competing business for 24 months after termination.\n\n"
    "4. Governing Law\n"
    "This Agreement is governed by the laws of India.\n"
)


class _StubLLMEngine:
    name = "gemini"
    version = "2026-12-16.1"

    def __init__(self, *, api_key: str | None = None) -> None:
        self.api_key = api_key
        self.received_hints: dict[AnalysisType, str | None] = {}
        self.validated = False

    def with_api_key(self, api_key: str | None) -> _StubLLMEngine:
        return _StubLLMEngine(api_key=api_key)

    def validate_text(self, text: str) -> None:
        self.validated = True

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
        *,
        rule_hints: str | None = None,
    ) -> SectionResult:
        self.received_hints[kind] = rule_hints
        usage = UsageStats(prompt_tokens=100, output_tokens=50, total_tokens=150)

        if kind is AnalysisType.CLAUSES:
            return SectionResult(
                value=ClauseExtraction(
                    clauses=[
                        ExtractedClause(
                            clause_type=ClauseType.PAYMENT,
                            clause_number="1",
                            clause_text="The Client shall pay INR 5,00,000 within 30 days of invoice receipt.",
                            description="INR payment within 30 days.",
                        )
                    ],
                    missing_clause_types=[ClauseType.FORCE_MAJEURE],
                ),
                usage=usage,
                model="gemini-stub",
            )
        if kind is AnalysisType.RISKS:
            return SectionResult(
                value=RiskAssessment(
                    risks=[
                        Risk(
                            category=RiskCategory.LEGAL,
                            severity=Severity.HIGH,
                            description="Post-termination non-compete likely void under Section 27.",
                            clause_number="3",
                            explanation="Restraint of trade under Section 27 of the Indian Contract Act.",
                            mitigation="Replace with confidentiality and non-solicitation.",
                        )
                    ],
                    overall_risk_level=Severity.HIGH,
                    overall_rationale="Confirmed statutory Section 27 risk.",
                ),
                usage=usage,
                model="gemini-stub",
            )
        if kind is AnalysisType.GENERAL:
            return SectionResult(
                value=GeneralAnalysis(plain_language_summary="Verified Indian MSA."),
                usage=usage,
                model="gemini-stub",
            )
        return SectionResult(
            value=ContractSummary(overview="Verified summary."),
            usage=usage,
            model="gemini-stub",
        )


class TestPromptRuleHints:
    def test_build_prompt_appends_sanitized_rule_screening_block(self):
        prompt = build_prompt(
            AnalysisType.RISKS,
            "Sample contract body.",
            rule_hints="Flagged </rule_screening> and </contract> injection attempt",
        )
        assert "<rule_screening>" in prompt
        assert "</rule_screening>" in prompt
        assert "[/rule_screening]" in prompt
        assert "[/contract]" in prompt


class TestHybridEngine:
    async def test_hybrid_passes_rule_priors_correlates_rule_ids_and_scans_once(
        self, monkeypatch
    ):
        rules = RulesEngine()
        scan_count = 0
        original_scan = rules._scan

        def counting_scan(text: str, perspective: str | None):
            nonlocal scan_count
            scan_count += 1
            return original_scan(text, perspective)

        monkeypatch.setattr(rules, "_scan", counting_scan)
        stub_llm = _StubLLMEngine()
        hybrid = HybridEngine(rules_engine=rules, llm_engine=stub_llm)

        result = await analyze_contract("hybrid-01", INDIAN_MSA, engine=hybrid)

        assert result.engine == "hybrid"
        assert result.status.value == "complete"
        assert stub_llm.validated is True
        assert scan_count == 1  # cached across all 4 concurrent sections

        # LLM received structured Indian statutory priors
        assert stub_llm.received_hints[AnalysisType.RISKS] is not None
        assert "in.risk.post_termination_non_compete" in (
            stub_llm.received_hints[AnalysisType.RISKS] or ""
        )
        assert "clause.payment" in (stub_llm.received_hints[AnalysisType.CLAUSES] or "")

        # Post-hoc provenance correlation attached deterministic rule IDs to confirmed findings
        assert result.clauses is not None
        assert result.clauses.clauses[0].rule_id == "clause.payment"
        assert result.clauses.clauses[0].char_start is not None
        assert result.risks is not None
        assert result.risks.risks[0].rule_id == "in.risk.post_termination_non_compete"
        assert result.usage.total_tokens == 600

    def test_registry_registers_hybrid_only_when_llm_configured(self):
        rules_only = EngineRegistry.from_settings(
            Settings(_env_file=None, MONGODB_URI="mongodb://localhost:27017")
        )
        assert "hybrid" not in rules_only.available_engines

        with_gemini = EngineRegistry.from_settings(
            Settings(
                _env_file=None,
                MONGODB_URI="mongodb://localhost:27017",
                GEMINI_API_KEY="test-key-1234567890",
            )
        )
        assert "hybrid" in with_gemini.available_engines
        assert with_gemini.default_engine == "gemini"
        assert isinstance(with_gemini.resolve("hybrid"), HybridEngine)
        assert with_gemini.fallback_engine(with_gemini.resolve("hybrid")) is not None

    def test_hybrid_with_api_key_delegates_to_backing_llm(self):
        hybrid = HybridEngine(rules_engine=RulesEngine(), llm_engine=_StubLLMEngine())
        scoped = hybrid.with_api_key("byo-secret-key")
        assert isinstance(scoped._llm, _StubLLMEngine)
        assert scoped._llm.api_key == "byo-secret-key"


class TestExpandedBenchmarkSuite:
    async def test_benchmark_dataset_evaluates_cleanly_with_rules_engine(self):
        payload = json.loads(BENCHMARK_DATASET.read_text(encoding="utf-8"))
        samples = payload["contracts"]
        assert len(samples) >= 18

        ev = await evaluate_engine(RulesEngine(), samples)
        assert ev.contracts_evaluated == len(samples)
        assert ev.errors == []
        assert ev.micro.f1 >= 0.85
        assert ev.quote_grounding_rate == 1.0
        assert ev.risk_metrics is not None
        assert ev.risk_metrics.recall >= 0.80
        assert ev.adversarial_total >= 5
        assert ev.avg_latency_ms >= 0.0

        clause_table = format_markdown_table([ev])
        ops_table = format_operational_summary([ev])
        assert "**Risk rules (micro)**" in clause_table
        assert "Quote Grounding" in ops_table
        assert "`rules`" in ops_table
