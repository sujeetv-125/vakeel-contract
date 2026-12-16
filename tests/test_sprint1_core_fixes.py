"""Regression tests for Sprint 1 core fixes: perspective provenance, atomic delete, PDF offsets."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bson import ObjectId
from pymongo.errors import PyMongoError
import pytest

from app.repository import analysis as analysis_repo
from app.repository import contracts as contracts_repo
from app.service import contracts_service, document_parser
from app.service.engines.rules import RulesEngine
from app.service.errors import AnalysisConflictError, UploadStorageError
from app.service.orchestrator import _clean_text, analyze_contract
from app.service.schemas import AnalysisType
from tests.conftest import add_contract


SAMPLE_CONTRACT = (
    "MASTER SERVICES AGREEMENT\n\n"
    "1. Payment Terms\n"
    "The Client shall pay INR 5,00,000 within 30 days of invoice receipt.\n\n"
    "2. Termination\n"
    "The Client may terminate this Agreement at any time at its sole discretion "
    "without cause or notice.\n"
)


class TestPerspectiveProvenance:
    async def test_perspective_is_normalized_persisted_and_preserved_across_partial_runs(
        self, client, db
    ):
        contract_id = add_contract(db, text=SAMPLE_CONTRACT)

        # 1. Run risks with messy whitespace perspective using offline rules engine.
        first = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={
                "types": ["risks"],
                "perspective": "  the   Vendor  ",
                "engine": "rules",
            },
        )
        assert first.status_code == 200
        payload = first.json()
        assert payload["perspective"] == "the Vendor"
        assert payload["last_run"]["perspective"] == "the Vendor"
        assert payload["section_meta"]["risks"]["perspective"] == "the Vendor"

        # 2. A follow-up summary-only run without perspective keeps top-level & risk provenance.
        second = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={"types": ["summary"], "engine": "rules"},
        )
        assert second.status_code == 200
        updated = second.json()
        assert updated["perspective"] == "the Vendor"
        assert updated["section_meta"]["risks"]["perspective"] == "the Vendor"
        assert updated["section_meta"]["summary"]["perspective"] is None
        assert updated["last_run"]["perspective"] is None

        # 3. GET /analysis/{id} returns the persisted perspective.
        fetched = (await client.get(f"/analysis/{contract_id}")).json()
        assert fetched["perspective"] == "the Vendor"
        assert fetched["section_meta"]["risks"]["perspective"] == "the Vendor"


class TestAtomicDeleteLock:
    async def test_delete_rejects_when_analysis_lease_is_active(self, client, db):
        contract_id = add_contract(db)
        db.analysis.documents.append(
            {
                "_id": ObjectId(),
                "contract_id": contract_id,
                "analysis_run_id": "active-run",
                "analysis_fence": 2,
                "analysis_started_at": datetime.now(timezone.utc),
                "analysis_lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }
        )

        resp = await client.delete(f"/contracts/{contract_id}")
        assert resp.status_code == 409
        assert "being analyzed" in resp.json()["detail"]
        assert len(db.contracts.documents) == 1
        assert db.analysis.documents[0]["analysis_run_id"] == "active-run"

    async def test_concurrent_delete_and_claim_lease_are_mutually_exclusive(self, configure, db):
        contract_id = add_contract(db)
        oid = ObjectId(contract_id)

        results = await asyncio.gather(
            contracts_service.delete_contract(contract_id),
            analysis_repo.claim_lease(oid),
            return_exceptions=True,
        )

        # Exactly one side wins; the other receives a conflict or not-found error.
        delete_outcome, claim_outcome = results
        if delete_outcome is None:
            assert isinstance(claim_outcome, (AnalysisConflictError, Exception))
            assert db.contracts.documents == []
            assert db.analysis.documents == []
        else:
            assert isinstance(delete_outcome, AnalysisConflictError)
            assert isinstance(claim_outcome, analysis_repo.AnalysisLease)
            assert len(db.contracts.documents) == 1

    async def test_delete_releases_lock_if_contract_delete_fails(
        self, configure, db, monkeypatch
    ):
        contract_id = add_contract(db)
        db.analysis.documents.append(
            {
                "_id": ObjectId(),
                "contract_id": contract_id,
                "status": "complete",
                "analysis_fence": 1,
            }
        )

        async def fail_delete(_oid):
            raise PyMongoError("simulated write failure")

        monkeypatch.setattr(contracts_repo, "delete_by_id", fail_delete)

        with pytest.raises(UploadStorageError):
            await contracts_service.delete_contract(contract_id)

        # Contract and existing analysis remain intact and unlocked for future runs.
        assert len(db.contracts.documents) == 1
        assert "analysis_run_id" not in db.analysis.documents[0]
        assert db.analysis.documents[0]["analysis_fence"] == 2


class TestPdfOffsetAlignment:
    async def test_pdf_offsets_do_not_drift_after_orchestrator_cleaning(
        self, tmp_path, monkeypatch
    ):
        pdf_path = tmp_path / "multi_page.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 dummy")

        pages = [
            SimpleNamespace(
                extract_text=lambda: (
                    "1. Payment Terms\n"
                    "The Client shall pay INR 5,00,000 within 30 days of invoice receipt.\n\n\n\n"
                )
            ),
            SimpleNamespace(
                extract_text=lambda: (
                    "\n\n\n2. Termination\n"
                    "Either party may terminate this Agreement upon 30 days prior written notice."
                )
            ),
        ]
        monkeypatch.setattr(
            document_parser,
            "PdfReader",
            lambda _path: SimpleNamespace(is_encrypted=False, pages=pages),
        )

        parsed = document_parser.extract_document(pdf_path)

        # Orchestrator text cleaning must be a strict no-op on extracted PDF text.
        assert _clean_text(parsed.text) == parsed.text
        assert len(parsed.page_offsets) == 2

        result = await analyze_contract(
            "pdf-offset-test",
            parsed.text,
            [AnalysisType.CLAUSES],
            engine=RulesEngine(),
            page_offsets=parsed.page_offsets,
        )
        assert result.clauses is not None
        by_type = {c.clause_type.value: c for c in result.clauses.clauses}
        assert by_type["payment"].page == 1
        assert by_type["termination"].page == 2
        assert parsed.text[by_type["termination"].char_start : by_type["termination"].char_end] == (
            by_type["termination"].clause_text
        )

    def test_scanned_pdf_error_mentions_ocr(self, tmp_path, monkeypatch):
        pdf_path = tmp_path / "scanned.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 dummy")

        monkeypatch.setattr(
            document_parser,
            "PdfReader",
            lambda _path: SimpleNamespace(
                is_encrypted=False,
                pages=[SimpleNamespace(extract_text=lambda: "")],
            ),
        )

        with pytest.raises(document_parser.DocumentParseError) as exc_info:
            document_parser.extract_document(pdf_path)

        message = str(exc_info.value)
        assert "No extractable text found in the document." in message
        assert "OCR" in message
