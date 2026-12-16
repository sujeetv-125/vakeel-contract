"""Regression tests for real-world PDF line wraps, party preambles, footers, and rule edge cases."""

from __future__ import annotations

from types import SimpleNamespace

from app.service import document_parser
from app.service.engines.rules import RulesEngine
from app.service.orchestrator import _clean_text, analyze_contract
from app.service.schemas import AnalysisType


WRAPPED_PDF_PAGE_1 = """\
MASTER SERVICES AGREEMENT

This Master Services Agreement (the "Agreement") is entered into on 15 January 2026
(the "Effective Date") by and between:

Acme Technologies Pvt. Ltd., a company incorporated under the Companies Act, 2013,
having its registered office at Outer Ring Road, Bengaluru, Karnataka 560103, India
(hereinafter referred to as the "Client"),

and

Beta Digital Solutions LLP, a limited liability partnership incorporated under the LLP Act, 2008,
having its registered office at Indiranagar, Bengaluru, Karnataka 560038, India
(hereinafter referred to as the "Vendor").

1. Scope and Modifications
The Client may modify the scope of services or fee structure
at any time without prior written consent.

2. Fees, Invoicing, and Payment Terms
The Client shall pay Vendor INR 18,00,000 within 30 days of invoice receipt plus applicable GST.
Master Services Agreement — Acme Technologies Pvt. Ltd. & Beta Digital Solutions LLP Page 1 of 2
"""

WRAPPED_PDF_PAGE_2 = """\
Page 2 of 2

3. Confidentiality and Non-Disclosure
Each Party shall keep Confidential Information confidential. Confidentiality obligations
under this Agreement shall survive indefinitely in perpetuity after expiration or termination.

4. Indemnification, Penalties, and Liability
Vendor shall indemnify and hold harmless the Client from any and all claims and losses whatsoever.
In the event of any delay exceeding 10 days on a milestone, Vendor shall pay
a penalty of INR 5,00,000 per delayed milestone.

5. Non-Compete
The Vendor shall refrain from competing in any similar or competing business or providing
services to competitors across India for a period of 24 months post-termination.

6. Governing Law, Arbitration, and Limitation of Claims
This Agreement shall be governed by the laws of India. Any dispute shall be resolved by a
sole arbitrator appointed solely by the Client under the Arbitration and Conciliation Act, 1996.
Any claim or legal proceeding under
this Agreement must be brought within 3 months of the cause of action arising or shall be
permanently barred and extinguished.
- 2 -
"""


class TestPdfRulesRegressions:
    async def test_wrapped_pdf_matches_all_statutory_rules_strips_footers_and_extracts_parties(
        self, tmp_path, monkeypatch
    ):
        pdf_path = tmp_path / "wrapped_msa.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 dummy")

        pages = [
            SimpleNamespace(extract_text=lambda: WRAPPED_PDF_PAGE_1),
            SimpleNamespace(extract_text=lambda: WRAPPED_PDF_PAGE_2),
        ]
        monkeypatch.setattr(
            document_parser,
            "PdfReader",
            lambda _path: SimpleNamespace(is_encrypted=False, pages=pages),
        )

        parsed = document_parser.extract_document(pdf_path)

        # Running footers and standalone page numbers are stripped cleanly.
        assert "Page 1 of 2" not in parsed.text
        assert "Page 2 of 2" not in parsed.text
        assert "\n- 2 -" not in parsed.text
        assert _clean_text(parsed.text) == parsed.text

        result = await analyze_contract(
            "wrapped-pdf-01",
            parsed.text,
            perspective="the Vendor",
            engine=RulesEngine(),
            page_offsets=parsed.page_offsets,
        )

        # Party extraction ignores (the "Agreement") / (the "Effective Date") and strips addresses.
        assert result.general is not None
        assert [(p.name, p.role) for p in result.general.parties] == [
            ("Acme Technologies Pvt. Ltd.", "Client"),
            ("Beta Digital Solutions LLP", "Vendor"),
        ]

        # Line-wrapped rules and hyphenated post-termination non-compete all fire.
        assert result.risks is not None
        rule_ids = {r.rule_id for r in result.risks.risks}
        assert {
            "risk.unilateral_amendment",
            "risk.perpetual_confidentiality",
            "in.risk.penalty_liquidated_damages",
            "in.risk.post_termination_non_compete",
            "in.risk.unilateral_arbitrator_appointment",
            "in.risk.restraint_of_legal_proceedings",
        }.issubset(rule_ids)

        # Penalty clause ("shall pay a penalty of INR 5,00,000") must NOT match clause.payment.
        assert result.clauses is not None
        payment_clauses = [
            c for c in result.clauses.clauses if c.clause_type.value == "payment"
        ]
        assert [c.clause_number for c in payment_clauses] == ["2"]

        # Verbatim excerpts and PDF page numbers remain exact.
        by_type = {c.clause_type.value: c for c in result.clauses.clauses}
        assert by_type["payment"].page == 1
        assert by_type["confidentiality"].page == 2
        assert by_type["governing_law_jurisdiction"].page == 2
        for clause in result.clauses.clauses:
            assert clause.char_start is not None and clause.char_end is not None
            assert parsed.text[clause.char_start : clause.char_end] == clause.clause_text

    async def test_expiration_phrasing_triggers_section_27_non_compete(self):
        text = (
            "SERVICES AGREEMENT\n\n"
            "This Agreement is made in Bengaluru, India.\n\n"
            "1. Non-Compete\n"
            "Following expiration or termination of this Agreement, Vendor shall not compete "
            "in any similar business for 12 months.\n"
        )
        result = await analyze_contract(
            "exp-noncompete",
            text,
            [AnalysisType.RISKS],
            engine=RulesEngine(),
        )
        assert result.risks is not None
        assert "in.risk.post_termination_non_compete" in {
            r.rule_id for r in result.risks.risks
        }

    def test_mid_page_page_reference_is_not_stripped(self, tmp_path, monkeypatch):
        pdf_path = tmp_path / "body_ref.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 dummy")
        body = (
            "1. Scope\n"
            "Refer to Schedule A on Page 2 of 4 for milestone acceptance criteria.\n"
            "2. Payment\n"
            "Client shall pay INR 5,00,000 within 30 days."
        )
        monkeypatch.setattr(
            document_parser,
            "PdfReader",
            lambda _path: SimpleNamespace(
                is_encrypted=False,
                pages=[SimpleNamespace(extract_text=lambda: body)],
            ),
        )

        parsed = document_parser.extract_document(pdf_path)
        assert "Page 2 of 4" in parsed.text
