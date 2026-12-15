"""Tests for PDF page offsets, post-hoc clause evidence positions, and scripts/evaluate.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.service import document_parser, orchestrator
from app.service.engines.base import SectionResult
from app.service.engines.rules import RulesEngine
from app.service.schemas import (
    ClauseExtraction,
    ClauseType,
    ExtractedClause,
)
from scripts.evaluate import (
    DEFAULT_DATASET,
    compute_metrics,
    evaluate_engine,
    format_markdown_table,
)


class TestPdfPageOffsets:
    def test_extract_document_computes_accurate_page_spans(self, tmp_path):
        pdf_path = tmp_path / "multi.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 dummy")

        pages = []
        for content in ("  Page one payment clause. ", "", "Page three governing law."):
            page = MagicMock()
            page.extract_text.return_value = content
            pages.append(page)
        reader = MagicMock(is_encrypted=False, pages=pages)

        with patch.object(document_parser, "PdfReader", return_value=reader):
            doc = document_parser.extract_document(pdf_path)

        assert doc.text == "Page one payment clause. \n\nPage three governing law."
        assert len(doc.page_offsets) == 2
        p1, p3 = doc.page_offsets
        assert p1["page"] == 1
        assert p3["page"] == 3
        assert "Page one payment clause." in doc.text[p1["start"] : p1["end"]]
        assert doc.text[p3["start"] : p3["end"]] == "Page three governing law."


class TestPostHocEvidenceOffsets:
    SOURCE = (
        "1. Payment\n"
        'The Client shall pay "all invoices" within thirty (30) days.\n\n'
        "2. Governing Law\n"
        "This Agreement shall be governed by the laws of India."
    )

    def test_attaches_char_start_char_end_and_page_with_smart_quotes_and_ellipsis(self):
        p2_start = self.SOURCE.index("2. Governing Law")
        page_offsets = [
            {"page": 1, "start": 0, "end": p2_start - 2},
            {"page": 2, "start": p2_start, "end": len(self.SOURCE)},
        ]
        extraction = ClauseExtraction(
            clauses=[
                ExtractedClause(
                    clause_type=ClauseType.PAYMENT,
                    clause_number="1",
                    clause_text="The Client shall pay \u201call invoices\u201d ... thirty (30) days.",
                    description="Payment.",
                ),
                ExtractedClause(
                    clause_type=ClauseType.GOVERNING_LAW_JURISDICTION,
                    clause_number="2",
                    clause_text="This Agreement shall be governed by the laws of India.",
                    description="Law.",
                ),
                ExtractedClause(
                    clause_type=ClauseType.TERMINATION,
                    clause_number="3",
                    clause_text="This completely paraphrased termination text does not exist verbatim.",
                    description="Paraphrased.",
                ),
            ]
        )

        warnings = orchestrator._verify_clause_quotes(
            extraction, self.SOURCE, page_offsets=page_offsets
        )

        c_pay, c_law, c_para = extraction.clauses
        assert c_pay.char_start is not None and c_pay.char_end is not None
        assert self.SOURCE[c_pay.char_start : c_pay.char_end].startswith("The Client shall pay")
        assert c_pay.page == 1

        assert c_law.char_start is not None and c_law.char_end is not None
        assert (
            self.SOURCE[c_law.char_start : c_law.char_end]
            == "This Agreement shall be governed by the laws of India."
        )
        assert c_law.page == 2

        assert c_para.char_start is None and c_para.char_end is None and c_para.page is None
        assert len(warnings) == 1 and "termination" in warnings[0]

    async def test_pdf_upload_and_rules_analysis_returns_page_numbers(
        self, client, db, configure, monkeypatch
    ):
        configure(GEMINI_API_KEY=None, GOOGLE_API_KEY=None, ANALYZER="rules")

        page1_text = (
            "MASTER SERVICES AGREEMENT\n\n"
            "1. Payment Terms\n"
            "The Client shall pay INR 5,00,000 within 30 days of invoice receipt."
        )
        page2_text = (
            "2. Governing Law\n"
            "This Agreement shall be governed by the laws of India and courts at Mumbai "
            "shall have exclusive jurisdiction."
        )

        p1, p2 = MagicMock(), MagicMock()
        p1.extract_text.return_value = page1_text
        p2.extract_text.return_value = page2_text
        reader = MagicMock(is_encrypted=False, pages=[p1, p2])
        monkeypatch.setattr(document_parser, "PdfReader", MagicMock(return_value=reader))

        upload = await client.post(
            "/contracts/upload",
            files={"file": ("contract.pdf", b"%PDF-1.4 fake bytes", "application/pdf")},
        )
        assert upload.status_code == 200
        contract_id = upload.json()["contract_id"]

        # page_offsets is stored internally but never leaked by GET /contracts/{id}.
        assert "page_offsets" in db.contracts.documents[0]
        public_contract = await client.get(f"/contracts/{contract_id}")
        assert "page_offsets" not in public_contract.text

        analyzed = await client.post(f"/analysis/analyze/{contract_id}?types=clauses")
        assert analyzed.status_code == 200
        clauses = analyzed.json()["clauses"]["clauses"]
        by_type = {c["clause_type"]: c for c in clauses}
        assert by_type["payment"]["page"] == 1
        assert by_type["governing_law_jurisdiction"]["page"] == 2
        assert by_type["payment"]["char_start"] is not None
        assert by_type["payment"]["char_end"] > by_type["payment"]["char_start"]


class TestEvaluationHarness:
    def test_compute_metrics_precision_recall_and_f1(self):
        pairs = [
            (
                {ClauseType.PAYMENT, ClauseType.TERMINATION},
                {ClauseType.PAYMENT, ClauseType.FORCE_MAJEURE},
            ),
            (
                {ClauseType.PAYMENT},
                {ClauseType.PAYMENT},
            ),
        ]
        per_clause, micro, macro_f1 = compute_metrics(pairs)
        assert per_clause[ClauseType.PAYMENT].precision == 1.0
        assert per_clause[ClauseType.PAYMENT].recall == 1.0
        assert per_clause[ClauseType.TERMINATION].recall == 0.0
        assert per_clause[ClauseType.FORCE_MAJEURE].precision == 0.0
        assert micro.tp == 2 and micro.fp == 1 and micro.fn == 1
        assert micro.f1 == pytest.approx(2 / 3)
        assert macro_f1 > 0.0

    async def test_evaluate_engine_on_bundled_cuad_sample_and_markdown_table(self):
        raw_dataset = await asyncio.to_thread(
            Path(DEFAULT_DATASET).read_text, encoding="utf-8"
        )
        payload = json.loads(raw_dataset)
        samples = payload["contracts"]
        assert len(samples) >= 5

        rules_eval = await evaluate_engine(RulesEngine(), samples)
        assert rules_eval.contracts_evaluated == len(samples)
        assert rules_eval.errors == []
        assert rules_eval.micro.precision >= 0.85
        assert rules_eval.micro.recall >= 0.85

        class PerfectFakeEngine:
            name = "fake_llm"
            version = "1.0"

            async def run_section(self, kind, text, perspective):
                match = next(s for s in samples if s["text"].strip() == text.strip())
                return SectionResult(
                    value=ClauseExtraction(
                        clauses=[
                            ExtractedClause(
                                clause_type=ClauseType(ct),
                                clause_text="excerpt",
                                description="d",
                            )
                            for ct in match["expected_clause_types"]
                        ]
                    ),
                    usage=None,
                    model="fake",
                )

        fake_eval = await evaluate_engine(PerfectFakeEngine(), samples)
        assert fake_eval.micro.f1 == 1.0

        table = format_markdown_table([rules_eval, fake_eval])
        assert "| Clause Type | rules P | rules R | rules F1 | fake_llm P | fake_llm R | fake_llm F1 |" in table
        assert "**Micro avg**" in table
        assert "**Macro F1**" in table
