import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from fastapi import HTTPException

from app import database
from app.database import ANALYSIS_INDEX_NAME
from app.repository import analysis as analysis_repo
from app.repository.analysis import AnalysisLease
from app.routes import analysis as analysis_routes
from app.service import analysis_service
from app.service.errors import (
    AnalysisConflictError,
    AnalysisLeaseLost,
    ContractAnalysisError,
)
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ContractAnalysis,
    ContractSummary,
    GeneralAnalysis,
    RiskAssessment,
    Severity,
    UsageStats,
)
from tests.fakes import FakeCollection, fake_registry


CONTRACT_TEXT = "This is a sufficiently long contract body for the tests. " * 3


def make_analysis(
    contract_id: str,
    *,
    general=None,
    clauses=None,
    risks=None,
    summary=None,
    status=AnalysisStatus.COMPLETE,
    errors=None,
) -> ContractAnalysis:
    return ContractAnalysis(
        contract_id=contract_id,
        engine="gemini",
        engine_version="2026-12-14.1",
        model="test-model",
        status=status,
        analyzed_at=datetime.now(timezone.utc),
        duration_seconds=1.25,
        general=general,
        clauses=clauses,
        risks=risks,
        summary=summary,
        errors=errors or {},
        warnings=[],
        usage=UsageStats(total_tokens=10),
        prompt_version="2026-12-14.1",
    )


def risk_result(contract_id: str) -> RiskAssessment:
    return RiskAssessment(
        risks=[],
        overall_risk_level=Severity.LOW,
        overall_rationale=f"Risks for {contract_id}",
    )


def contract_document(
    oid: ObjectId,
    *,
    status: str = "uploaded",
) -> dict:
    return {
        "_id": oid,
        "filename": "contract.txt",
        "text_content": CONTRACT_TEXT,
        "status": status,
    }


def analysis_collection(documents: list[dict] | None = None) -> FakeCollection:
    return FakeCollection(
        documents or [],
        index_information={
            "_id_": {"key": [("_id", 1)]},
            ANALYSIS_INDEX_NAME: {
                "key": [("contract_id", 1)],
                "unique": True,
            },
        },
    )


def locked_analysis_document(
    contract_id: str,
    *,
    run_id: str,
    fence: int,
    lease_expires_at: datetime | None = None,
    status: str | None = None,
) -> dict:
    document = {
        "contract_id": contract_id,
        "analysis_run_id": run_id,
        "analysis_fence": fence,
        "analysis_started_at": datetime.now(timezone.utc),
        "analysis_lease_expires_at": lease_expires_at
        or datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    if status is not None:
        document["status"] = status
    return document


class AnalysisPartialUpdateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.contracts = FakeCollection([contract_document(self.oid)])

        self.existing = {
            "contract_id": self.contract_id,
            "model": "old-model",
            "status": "complete",
            "analyzed_at": "2025-01-01T00:00:00Z",
            "duration_seconds": 9.0,
            "general": {"contract_type": "service"},
            "clauses": {"clauses": [{"clause_type": "payment"}]},
            "risks": {"overall_risk_level": "high"},
            "summary": {"overview": "old summary"},
            "errors": {"summary": "old failure"},
            "warnings": ["old clause warning"],
            "usage": {"total_tokens": 123},
        }
        self.analysis = analysis_collection([self.existing])

    async def _run(self, result: ContractAnalysis, types: list[AnalysisType]):
        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_service,
                "analyze_contract",
                new=AsyncMock(return_value=result),
            ),
        ):
            return await analysis_routes.analyze(
                self.contract_id,
                types=types,
                perspective=None,
                engine=None,
                x_llm_api_key=None,
                registry=fake_registry(),
            )

    async def test_risks_only_update_preserves_previous_sections(self):
        await self._run(
            make_analysis(self.contract_id, risks=risk_result(self.contract_id)),
            [AnalysisType.RISKS],
        )

        saved = self.analysis.documents[0]
        self.assertEqual(saved["general"], self.existing["general"])
        self.assertEqual(saved["clauses"], self.existing["clauses"])
        self.assertEqual(saved["summary"], self.existing["summary"])
        self.assertEqual(saved["warnings"], self.existing["warnings"])
        self.assertEqual(saved["risks"]["overall_rationale"], f"Risks for {self.contract_id}")
        self.assertEqual(saved["model"], "test-model")

        save_update = next(
            update
            for _, update, _ in self.analysis.update_calls
            if "risks" in (update.get("$set") or {})
        )
        update_set = save_update["$set"]
        self.assertNotIn("general", update_set)
        self.assertNotIn("clauses", update_set)
        self.assertNotIn("summary", update_set)
        self.assertIn("risks", update_set)
        self.assertIn("last_run", update_set)
        self.assertEqual(update_set["last_run"]["requested_sections"], ["risks"])
        self.assertEqual(saved["errors"], {"summary": "old failure"})

        stored_contract = self.contracts.documents[0]
        self.assertEqual(stored_contract["status"], "processed")
        self.assertNotIn("analysis_run_id", stored_contract)
        self.assertNotIn("analysis_started_at", stored_contract)
        self.assertNotIn("analysis_lease_expires_at", stored_contract)

    async def test_all_four_sections_are_saved(self):
        result = make_analysis(
            self.contract_id,
            general=GeneralAnalysis(plain_language_summary="general"),
            clauses=ClauseExtraction(),
            risks=risk_result(self.contract_id),
            summary=ContractSummary(overview="summary"),
        )

        await self._run(
            result,
            [
                AnalysisType.GENERAL,
                AnalysisType.CLAUSES,
                AnalysisType.RISKS,
                AnalysisType.SUMMARY,
            ],
        )

        saved = self.analysis.documents[0]
        for field in ("general", "clauses", "risks", "summary"):
            self.assertIn(field, saved)
        self.assertEqual(saved["general"]["plain_language_summary"], "general")
        self.assertEqual(saved["summary"]["overview"], "summary")

    async def test_failed_requested_section_does_not_delete_saved_one(self):
        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_service,
                "analyze_contract",
                new=AsyncMock(
                    side_effect=ContractAnalysisError(
                        "all failed", {"risks": "quota exhausted"}
                    )
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                    engine=None,
                    x_llm_api_key=None,
                    registry=fake_registry(),
                )

        self.assertEqual(raised.exception.status_code, 502)
        saved = self.analysis.documents[0]
        self.assertEqual(saved["risks"], self.existing["risks"])
        self.assertNotIn("analysis_run_id", saved)
        self.assertEqual(self.contracts.documents[0]["status"], "processed")
        self.assertEqual(saved["last_failure"]["errors"], {"risks": "quota exhausted"})


class AnalysisLockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.now = datetime.now(timezone.utc)

    async def test_active_lease_returns_409(self):
        contracts = FakeCollection([contract_document(self.oid, status="in_progress")])
        analysis = analysis_collection(
            [
                locked_analysis_document(
                    self.contract_id,
                    run_id="active-run",
                    fence=1,
                    lease_expires_at=self.now + timedelta(minutes=5),
                )
            ]
        )
        analyzer = AsyncMock(return_value=make_analysis(self.contract_id))

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(analysis_service, "analyze_contract", new=analyzer),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                    engine=None,
                    x_llm_api_key=None,
                    registry=fake_registry(),
                )

        self.assertEqual(raised.exception.status_code, 409)
        analyzer.assert_not_awaited()
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "active-run")

    async def test_expired_lease_can_be_acquired(self):
        expired = self.now - timedelta(minutes=5)
        contracts = FakeCollection([contract_document(self.oid, status="in_progress")])
        analysis = analysis_collection(
            [
                locked_analysis_document(
                    self.contract_id,
                    run_id="crashed-run",
                    fence=2,
                    lease_expires_at=expired,
                )
            ]
        )

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                analysis_service,
                "analyze_contract",
                new=AsyncMock(
                    return_value=make_analysis(
                        self.contract_id,
                        risks=risk_result(self.contract_id),
                    )
                ),
            ),
        ):
            await analysis_routes.analyze(
                self.contract_id,
                types=[AnalysisType.RISKS],
                perspective=None,
                engine=None,
                x_llm_api_key=None,
                registry=fake_registry(),
            )

        self.assertEqual(contracts.documents[0]["status"], "processed")
        self.assertNotIn("analysis_run_id", analysis.documents[0])
        self.assertEqual(analysis.documents[0]["analysis_fence"], 3)

    async def test_concurrent_claims_allow_exactly_one_run(self):
        contracts = FakeCollection([contract_document(self.oid)])
        analysis = analysis_collection()
        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            results = await asyncio.gather(
                analysis_repo.claim_lease(self.oid),
                analysis_repo.claim_lease(self.oid),
                return_exceptions=True,
            )

        successes = [
            result for result in results if isinstance(result, AnalysisLease)
        ]
        failures = [
            result for result in results if isinstance(result, AnalysisConflictError)
        ]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(len(analysis.documents), 1)
        self.assertEqual(analysis.documents[0]["analysis_run_id"], successes[0].run_id)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertNotIn("analysis_run_id", contracts.documents[0])

    async def test_old_run_cannot_release_newer_run(self):
        contracts = FakeCollection([contract_document(self.oid, status="in_progress")])
        analysis = analysis_collection(
            [
                locked_analysis_document(
                    self.contract_id,
                    run_id="new-run",
                    fence=2,
                    lease_expires_at=self.now + timedelta(minutes=5),
                )
            ]
        )
        old_lease = AnalysisLease(self.oid, self.contract_id, "old-run", 1)

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            released = await analysis_repo.release_lease(old_lease, "processed")

        self.assertFalse(released)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "new-run")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 2)

    async def test_current_run_can_release_lock(self):
        contracts = FakeCollection([contract_document(self.oid, status="in_progress")])
        analysis = analysis_collection(
            [
                locked_analysis_document(
                    self.contract_id,
                    run_id="current-run",
                    fence=1,
                    lease_expires_at=self.now + timedelta(minutes=5),
                )
            ]
        )
        lease = AnalysisLease(self.oid, self.contract_id, "current-run", 1)

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            released = await analysis_repo.release_lease(lease, "failed")

        self.assertTrue(released)
        self.assertEqual(contracts.documents[0]["status"], "failed")
        self.assertNotIn("analysis_run_id", analysis.documents[0])
        self.assertEqual(analysis.documents[0]["analysis_fence"], 1)

    async def test_lease_is_renewed_during_long_analysis(self):
        old_deadline = self.now + timedelta(seconds=1)
        contracts = FakeCollection([contract_document(self.oid, status="in_progress")])
        analysis = analysis_collection(
            [
                locked_analysis_document(
                    self.contract_id,
                    run_id="long-run",
                    fence=1,
                    lease_expires_at=old_deadline,
                )
            ]
        )
        lease = AnalysisLease(self.oid, self.contract_id, "long-run", 1)

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(analysis_service, "ANALYSIS_LEASE_RENEW_INTERVAL", 0.01),
        ):
            task = asyncio.create_task(analysis_service.renew_analysis_lock(lease))
            await asyncio.sleep(0.05)
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        self.assertGreater(
            analysis.documents[0]["analysis_lease_expires_at"], old_deadline
        )
        self.assertNotIn("analysis_lease_expires_at", contracts.documents[0])

    async def test_cancelled_analysis_releases_lock(self):
        contracts = FakeCollection([contract_document(self.oid)])
        analysis = analysis_collection()

        async def cancelled(*args, **kwargs):
            raise asyncio.CancelledError

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(analysis_service, "analyze_contract", new=cancelled),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                    engine=None,
                    x_llm_api_key=None,
                    registry=fake_registry(),
                )

        self.assertEqual(contracts.documents[0]["status"], "failed")
        self.assertNotIn("analysis_run_id", analysis.documents[0])

    async def test_old_run_cannot_save_results_after_newer_run_takes_over(self):
        contracts = FakeCollection([contract_document(self.oid)])
        existing = {
            "contract_id": self.contract_id,
            "risks": {"overall_risk_level": "high"},
        }
        analysis = analysis_collection([existing])

        async def analyzer_then_newer_run(*args, **kwargs):
            analysis.documents[0].update(
                {
                    "analysis_run_id": "newer-run",
                    "analysis_fence": 99,
                    "analysis_started_at": self.now,
                    "analysis_lease_expires_at": self.now + timedelta(minutes=5),
                }
            )
            contracts.documents[0]["status"] = "in_progress"
            return make_analysis(
                self.contract_id,
                risks=risk_result(self.contract_id),
            )

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                analysis_service,
                "analyze_contract",
                new=analyzer_then_newer_run,
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                    engine=None,
                    x_llm_api_key=None,
                    registry=fake_registry(),
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(analysis.documents[0]["risks"], existing["risks"])
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "newer-run")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 99)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")

    async def test_expired_owner_cannot_overwrite_newer_fenced_results(self):
        contracts = FakeCollection([contract_document(self.oid)])
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            lease_a = await analysis_repo.claim_lease(self.oid)

            expired = self.now - timedelta(seconds=1)
            analysis.documents[0]["analysis_lease_expires_at"] = expired
            lease_b = await analysis_repo.claim_lease(self.oid)
            self.assertGreater(lease_b.fence, lease_a.fence)

            await analysis_repo.save_analysis(
                lease_b,
                make_analysis(
                    self.contract_id,
                    risks=RiskAssessment(
                        risks=[],
                        overall_risk_level=Severity.CRITICAL,
                        overall_rationale="run B result",
                    ),
                ),
                [AnalysisType.RISKS],
            )
            with self.assertRaises(AnalysisLeaseLost):
                await analysis_repo.save_analysis(
                    lease_a,
                    make_analysis(
                        self.contract_id,
                        risks=risk_result(self.contract_id),
                    ),
                    [AnalysisType.RISKS],
                )

            self.assertEqual(
                analysis.documents[0]["risks"]["overall_rationale"],
                "run B result",
            )
            self.assertEqual(
                analysis.documents[0]["analysis_run_id"], lease_b.run_id
            )
            released = await analysis_repo.release_lease(lease_a, "processed")
            self.assertFalse(released)
            self.assertEqual(
                analysis.documents[0]["analysis_run_id"], lease_b.run_id
            )

    async def test_active_lease_allows_save_and_expired_lease_does_not(self):
        contracts = FakeCollection([contract_document(self.oid)])
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            lease = await analysis_repo.claim_lease(self.oid)
            document = await analysis_repo.save_analysis(
                lease,
                make_analysis(
                    self.contract_id, risks=risk_result(self.contract_id)
                ),
                [AnalysisType.RISKS],
            )
            self.assertIn("risks", document)

            analysis.documents[0]["analysis_lease_expires_at"] = (
                self.now - timedelta(seconds=1)
            )
            with self.assertRaises(AnalysisLeaseLost):
                await analysis_repo.save_analysis(
                    lease,
                    make_analysis(
                        self.contract_id, risks=risk_result(self.contract_id)
                    ),
                    [AnalysisType.RISKS],
                )


if __name__ == "__main__":
    unittest.main()
