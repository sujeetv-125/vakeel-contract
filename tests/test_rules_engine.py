"""Tests for the clause segmenter, YAML rule loader, and RulesEngine."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.service.engines.rule_loader import RuleLoadError, load_rule_set
from app.service.engines.rules import RULES_ENGINE_WARNING, RulesEngine
from app.service.engines.segmenter import segment_contract
from app.service.orchestrator import _clean_text, analyze_contract
from app.service.schemas import AnalysisType, Severity
from tests.conftest import add_contract


FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestSegmenter:
    def test_splits_numbered_and_labeled_headings_with_exact_offsets(self):
        text = (
            "SERVICES AGREEMENT\n\n"
            "1. Fees\nClient shall pay USD 10,000.\n\n"
            "Section 4(b): Termination\nEither party may terminate on 30 days notice.\n\n"
            "Clause 12.3 - Governing Law\nGoverned by the laws of England.\n"
        )
        segments = segment_contract(text)
        assert [s.clause_number for s in segments] == [
            None,
            "1",
            "Section 4(b)",
            "Clause 12.3",
        ]
        for seg in segments:
            assert text[seg.start : seg.end] == seg.text

    def test_does_not_split_on_years_or_oversized_unnumbered_text_is_chunked(self):
        text = "2026. This unnumbered contract body repeats. " * 200
        segments = segment_contract(text, max_segment_chars=500)
        assert len(segments) > 1
        assert all(s.clause_number is None for s in segments)
        assert all(len(s.text) <= 500 for s in segments)


class TestRuleLoader:
    def test_loads_built_in_core_and_india_packs(self):
        rule_set = load_rule_set()
        names = [pack.pack for pack in rule_set.packs]
        assert "core" in names
        assert "in" in names
        assert "core:" in rule_set.version

    def test_rejects_unbounded_dot_star_regex(self, tmp_path):
        (tmp_path / "bad.yaml").write_text(
            "pack: bad\nversion: '1'\nrules:\n"
            "  - id: r1\n    kind: clause\n    clause_type: payment\n"
            "    description: bad\n    any_of: ['pay.*now']\n",
            encoding="utf-8",
        )
        with pytest.raises(RuleLoadError, match="unbounded wildcard"):
            load_rule_set(tmp_path)

    def test_rejects_nested_quantifier_regex(self, tmp_path):
        (tmp_path / "bad.yaml").write_text(
            "pack: bad\nversion: '1'\nrules:\n"
            "  - id: r1\n    kind: clause\n    clause_type: payment\n"
            "    description: bad\n    any_of: ['(a+)+b']\n",
            encoding="utf-8",
        )
        with pytest.raises(RuleLoadError, match="nested quantifier"):
            load_rule_set(tmp_path)

    def test_rejects_duplicate_rule_ids(self, tmp_path):
        (tmp_path / "dup.yaml").write_text(
            "pack: dup\nversion: '1'\nrules:\n"
            "  - id: same\n    kind: clause\n    clause_type: payment\n"
            "    description: one\n    any_of: ['invoice']\n"
            "  - id: same\n    kind: clause\n    clause_type: payment\n"
            "    description: two\n    any_of: ['fees']\n",
            encoding="utf-8",
        )
        with pytest.raises(RuleLoadError, match="Duplicate rule id"):
            load_rule_set(tmp_path)


class TestRulesEngine:
    async def test_golden_indian_msa_matches_expected_snapshot(self):
        text = (FIXTURES_DIR / "sample_in_services.txt").read_text(encoding="utf-8")
        cleaned = _clean_text(text)
        expected = json.loads(
            (FIXTURES_DIR / "sample_in_services.expected.json").read_text(encoding="utf-8")
        )

        engine = RulesEngine()
        result = await analyze_contract("golden-in-msa", text, engine=engine)
        actual = result.model_dump(mode="json")

        for clause in actual["clauses"]["clauses"]:
            start = clause.pop("char_start")
            end = clause.pop("char_end")
            assert isinstance(start, int) and isinstance(end, int) and end > start
            assert cleaned[start:end] == clause["clause_text"]
            assert clause["page"] is None

        for volatile in (
            "analyzed_at",
            "duration_seconds",
            "engine_version",
            "prompt_version",
            "section_meta",
            "usage",
        ):
            actual.pop(volatile, None)

        assert actual == expected
        assert result.section_meta["clauses"].engine == "rules"
        assert result.section_meta["risks"].model == "rules"

    async def test_india_pack_does_not_activate_on_non_indian_contract(self):
        us_contract = (
            "CONSULTING AGREEMENT\n\n"
            "This Consulting Agreement is between Northstar Inc. and River LLC dated 2026-03-01.\n\n"
            "1. Non-Compete\n"
            "Consultant agrees to a post-termination non-compete for 12 months after termination.\n\n"
            "2. Governing Law\n"
            "This Agreement is governed by the laws of the State of Delaware.\n"
        )
        result = await analyze_contract(
            "us-1", us_contract, [AnalysisType.RISKS], engine=RulesEngine()
        )
        assert result.risks is not None
        rule_ids = [r.rule_id for r in result.risks.risks]
        assert "in.risk.post_termination_non_compete" not in rule_ids
        assert RULES_ENGINE_WARNING in result.warnings

    async def test_perspective_upgrades_matching_risk_severity(self):
        contract = (
            "SAAS SUBSCRIPTION AGREEMENT\n\n"
            "1. Term and Renewal\n"
            "The initial term is 12 months and this Agreement shall automatically renew for "
            "successive 12 month terms unless cancelled with 60 days prior written notice.\n\n"
            "2. Limitation of Liability\n"
            "Aggregate liability shall be limited to fees paid.\n\n"
            "3. Termination\n"
            "Either party may terminate this Agreement for cause.\n\n"
            "4. Confidentiality\n"
            "Each party shall keep Confidential Information confidential.\n\n"
            "5. Governing Law\n"
            "Governed by the laws of England.\n"
        )
        neutral = await analyze_contract(
            "p1", contract, [AnalysisType.RISKS], engine=RulesEngine()
        )
        client_view = await analyze_contract(
            "p1",
            contract,
            [AnalysisType.RISKS],
            perspective="the Client",
            engine=RulesEngine(),
        )
        assert neutral.risks is not None and client_view.risks is not None
        neutral_auto = next(r for r in neutral.risks.risks if r.rule_id == "risk.auto_renewal")
        client_auto = next(r for r in client_view.risks.risks if r.rule_id == "risk.auto_renewal")
        assert neutral_auto.severity is Severity.MEDIUM
        assert client_auto.severity is Severity.HIGH
        assert "the Client" in client_auto.explanation

    async def test_http_endpoint_runs_rules_engine_with_no_api_keys(
        self, client, db, configure
    ):
        configure(GEMINI_API_KEY=None, GOOGLE_API_KEY=None, ANALYZER="auto")
        text = (FIXTURES_DIR / "sample_in_services.txt").read_text(encoding="utf-8")
        contract_id = add_contract(db, text=text)

        response = await client.post(f"/analysis/analyze/{contract_id}")
        assert response.status_code == 200
        payload = response.json()
        assert payload["engine"] == "rules"
        assert payload["model"] == "rules"
        assert payload["clauses"]["clauses"]
        assert payload["risks"]["overall_risk_level"] == "critical"
        assert RULES_ENGINE_WARNING in payload["warnings"]
