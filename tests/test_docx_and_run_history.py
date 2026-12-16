"""Tests for secure DOCX ingestion and immutable analysis_runs history + comparison."""

from __future__ import annotations

import io
from pathlib import Path
import zipfile

import pytest

from app.service.document_parser import (
    DocumentParseError,
    detect_content_mismatch,
    extract_document,
)
from tests.conftest import API_KEY_A, API_KEY_B, add_contract


_DOCX_XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>MASTER SERVICES AGREEMENT</w:t></w:r></w:p>
    <w:p><w:r><w:t>1. Payment Terms</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Milestone</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>Fee</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Delivery</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>Client shall pay INR 5,00,000 within 30 days of invoice plus GST.</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
    <w:p><w:r><w:t>2. Termination</w:t></w:r></w:p>
    <w:p><w:r><w:t>The Client may terminate this Agreement at any time at its sole discretion without cause or notice.</w:t></w:r></w:p>
  </w:body>
</w:document>
"""


def _build_docx_bytes(xml_content: str = _DOCX_XML_TEMPLATE) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml_content.encode("utf-8"))
    return buf.getvalue()


class TestDocxIngestion:
    def test_extracts_paragraphs_and_tables_in_order(self, tmp_path: Path):
        docx_path = tmp_path / "agreement.docx"
        docx_path.write_bytes(_build_docx_bytes())

        assert detect_content_mismatch(docx_path, ".docx") is None
        parsed = extract_document(docx_path)
        assert "MASTER SERVICES AGREEMENT" in parsed.text
        assert "Milestone | Fee" in parsed.text
        assert "INR 5,00,000" in parsed.text
        assert "2. Termination" in parsed.text
        assert parsed.text.index("1. Payment Terms") < parsed.text.index("Milestone | Fee")
        assert parsed.text.index("Milestone | Fee") < parsed.text.index("2. Termination")
        assert parsed.page_offsets == []

    def test_rejects_spoofed_docx_and_zip_without_document_xml(self, tmp_path: Path):
        fake = tmp_path / "fake.docx"
        fake.write_bytes(b"not a zip at all")
        assert detect_content_mismatch(fake, ".docx") is not None

        wrong_zip = tmp_path / "wrong.docx"
        with zipfile.ZipFile(wrong_zip, "w") as zf:
            zf.writestr("hello.txt", b"hi")
        assert detect_content_mismatch(wrong_zip, ".docx") is not None

    def test_rejects_xxe_doctype_in_docx(self, tmp_path: Path):
        malicious = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
        )
        path = tmp_path / "xxe.docx"
        path.write_bytes(_build_docx_bytes(malicious))

        with pytest.raises(DocumentParseError, match="disallowed DTD"):
            extract_document(path)

    async def test_upload_and_analyze_docx_over_http(self, client):
        docx_bytes = _build_docx_bytes()
        upload = await client.post(
            "/contracts/upload",
            files={
                "file": (
                    "msa.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert upload.status_code == 200
        contract_id = upload.json()["contract_id"]

        analyzed = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={"engine": "rules"},
        )
        assert analyzed.status_code == 200
        body = analyzed.json()
        clause_types = {c["clause_type"] for c in body["clauses"]["clauses"]}
        assert {"payment", "termination"}.issubset(clause_types)


class TestAnalysisRunHistoryAndCompare:
    SAMPLE = (
        "MASTER SERVICES AGREEMENT\n\n"
        "1. Payment Terms\n"
        "The Client shall pay INR 5,00,000 within 30 days of invoice plus GST.\n\n"
        "2. Termination\n"
        "The Client may terminate this Agreement at any time at its sole discretion "
        "without cause or notice.\n\n"
        "3. Non-Compete\n"
        "The Vendor shall not compete in any competing business for 24 months after termination.\n"
    )

    async def test_runs_are_recorded_paginated_compared_and_cleaned_up_on_delete(
        self, client, db
    ):
        contract_id = add_contract(db, text=self.SAMPLE)

        # Run 1: neutral perspective, all 4 sections
        first = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={"engine": "rules"},
        )
        assert first.status_code == 200

        # Run 2: Vendor perspective, risks only
        second = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={
                "engine": "rules",
                "types": ["risks"],
                "perspective": "the Vendor",
            },
        )
        assert second.status_code == 200

        history = await client.get(f"/analysis/{contract_id}/runs?limit=1&offset=0")
        assert history.status_code == 200
        page1 = history.json()
        assert page1["total"] == 2
        assert len(page1["runs"]) == 1
        latest_run = page1["runs"][0]
        assert latest_run["perspective"] == "the Vendor"
        assert latest_run["requested_sections"] == ["risks"]

        all_runs = (await client.get(f"/analysis/{contract_id}/runs")).json()["runs"]
        assert len(all_runs) == 2
        run_b_id = all_runs[0]["run_id"]  # newest (Vendor perspective, risks only)
        run_a_id = all_runs[1]["run_id"]  # oldest (neutral, all 4 sections)

        cmp_resp = await client.get(
            f"/analysis/{contract_id}/compare",
            params={"run_a": run_a_id, "run_b": run_b_id},
        )
        assert cmp_resp.status_code == 200
        diff = cmp_resp.json()
        assert diff["run_a"]["run_id"] == run_a_id
        assert diff["run_b"]["run_id"] == run_b_id
        assert diff["run_b"]["perspective"] == "the Vendor"
        assert "payment" in diff["clauses_only_in_a"]
        assert diff["clauses_only_in_b"] == []
        assert "in.risk.post_termination_non_compete" in diff["risk_rules_in_both"]
        assert diff["risk_count_a"] == diff["risk_count_b"]

        # Unknown run_id returns 404
        missing = await client.get(
            f"/analysis/{contract_id}/compare",
            params={"run_a": run_a_id, "run_b": "nonexistent"},
        )
        assert missing.status_code == 404

        # Deleting the contract also removes its run history
        deleted = await client.delete(f"/contracts/{contract_id}")
        assert deleted.status_code == 204
        assert db.analysis_runs.documents == []

    async def test_run_history_enforces_owner_isolation(self, client, db, configure):
        configure(AUTH_ENABLED=True, API_KEYS=f"{API_KEY_A},{API_KEY_B}")

        upload = await client.post(
            "/contracts/upload",
            headers={"X-API-Key": API_KEY_A},
            files={"file": ("msa.txt", self.SAMPLE.encode("utf-8"), "text/plain")},
        )
        contract_id = upload.json()["contract_id"]

        await client.post(
            f"/analysis/analyze/{contract_id}",
            headers={"X-API-Key": API_KEY_A},
            params={"engine": "rules"},
        )

        own_runs = await client.get(
            f"/analysis/{contract_id}/runs",
            headers={"X-API-Key": API_KEY_A},
        )
        other_runs = await client.get(
            f"/analysis/{contract_id}/runs",
            headers={"X-API-Key": API_KEY_B},
        )
        assert own_runs.status_code == 200
        assert own_runs.json()["total"] == 1
        assert other_runs.status_code == 404
