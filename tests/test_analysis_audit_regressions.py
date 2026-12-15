import asyncio
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from app import database
from app.config import Settings
from app.database import (
    ANALYSIS_INDEX_NAME,
    AnalysisIndexError,
    ensure_indexes,
    preflight_analysis_contract_ids,
    normalize_analysis_contract_ids,
    recover_stale_analysis_locks,
)
from app.routes import analysis as analysis_routes
from app.routes import contracts as contracts_routes
from app.service.gemini_analyze import ContractAnalysisError
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ContractAnalysis,
    ContractSummary,
    GeneralAnalysis,
    RiskAssessment,
    Severity,
    UsageStats,
)
from tests.fakes import FakeCollection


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
    usage=None,
) -> ContractAnalysis:
    return ContractAnalysis(
        contract_id=contract_id,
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
        usage=usage or UsageStats(total_tokens=10),
    )


def risk_result(contract_id: str, *, severity=Severity.LOW, rationale=None) -> RiskAssessment:
    return RiskAssessment(
        risks=[],
        overall_risk_level=severity,
        overall_rationale=rationale or f"Risks for {contract_id}",
    )


def contract_document(
    oid: ObjectId,
    *,
    status: str = "uploaded",
    lease_expires_at=...,
    run_id: str | None = None,
    started_at: datetime | None = None,
    fence: int | None = None,
) -> dict:
    document = {
        "_id": oid,
        "filename": "contract.txt",
        "text_content": CONTRACT_TEXT,
        "status": status,
    }
    if lease_expires_at is not ...:
        document["analysis_lease_expires_at"] = lease_expires_at
    if run_id is not None:
        document["analysis_run_id"] = run_id
    if started_at is not None:
        document["analysis_started_at"] = started_at
    if fence is not None:
        document["analysis_fence"] = fence
    return document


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


def locked_document(
    contract_id: str,
    *,
    run_id: str,
    fence: int,
    lease_expires_at: datetime | None = None,
) -> dict:
    return {
        "_id": ObjectId(),
        "contract_id": contract_id,
        "analysis_run_id": run_id,
        "analysis_fence": fence,
        "analysis_started_at": datetime.now(timezone.utc),
        "analysis_lease_expires_at": lease_expires_at
        or datetime.now(timezone.utc) + timedelta(minutes=5),
    }


class CanonicalContractIdTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.canonical = str(self.oid)
        self.uppercase = self.canonical.upper()
        self.mixed = self.canonical[:8].upper() + self.canonical[8:]

    def test_all_casing_variants_resolve_to_one_canonical_id(self):
        self.assertEqual(
            analysis_routes._canonical_contract_id(self.canonical),
            self.canonical,
        )
        self.assertEqual(
            analysis_routes._canonical_contract_id(self.uppercase),
            self.canonical,
        )
        self.assertEqual(
            analysis_routes._canonical_contract_id(self.mixed),
            self.canonical,
        )

    async def test_analyze_and_get_with_different_casing_share_one_document(self):
        contracts = FakeCollection([contract_document(self.oid)])
        analysis = analysis_collection()

        for url_id in (self.uppercase, self.canonical, self.mixed):
            with (
                patch.object(database, "contracts_collection", contracts),
                patch.object(database, "analysis_collection", analysis),
                patch.object(
                    analysis_routes,
                    "analyze_contract",
                    new=AsyncMock(
                        return_value=make_analysis(
                            self.canonical,
                            risks=risk_result(self.canonical),
                        )
                    ),
                ),
            ):
                result = await analysis_routes.analyze(
                    url_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                )

        self.assertEqual(len(analysis.documents), 1)
        self.assertEqual(analysis.documents[0]["contract_id"], self.canonical)
        self.assertEqual(result.contract_id, self.canonical)

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            by_upper = await analysis_routes.get_analysis(self.uppercase)
            by_lower = await analysis_routes.get_analysis(self.canonical)
            by_mixed = await analysis_routes.get_analysis(self.mixed)

        self.assertEqual(by_upper.contract_id, self.canonical)
        self.assertEqual(by_lower.contract_id, self.canonical)
        self.assertEqual(by_mixed.contract_id, self.canonical)

    async def test_preflight_and_normalization_report_collisions_without_merging(self):
        shared = ObjectId()
        safe = ObjectId()
        analysis = analysis_collection(
            [
                {"_id": ObjectId(), "contract_id": str(shared)},
                {"_id": ObjectId(), "contract_id": str(shared).upper()},
                {"_id": ObjectId(), "contract_id": str(safe).upper()},
                {"_id": ObjectId()},
                {"_id": ObjectId(), "contract_id": "not-an-object-id"},
            ]
        )

        report = await preflight_analysis_contract_ids(analysis)
        self.assertEqual(len(report.non_canonical), 2)
        self.assertEqual(len(report.collisions), 2)
        self.assertEqual(len(report.missing_or_invalid), 2)
        self.assertTrue(report.needs_manual_review)

        normalized = await normalize_analysis_contract_ids(analysis, apply=True)
        self.assertEqual(len(normalized.normalized), 1)
        self.assertEqual(normalized.normalized[0].canonical_id, str(safe))

        ids = [document.get("contract_id") for document in analysis.documents]
        self.assertIn(str(shared), ids)
        self.assertIn(str(shared).upper(), ids)
        self.assertIn(str(safe), ids)
        self.assertNotIn(str(safe).upper(), ids)
        self.assertEqual(len(analysis.documents), 5)


class AnalysisHttpAllowlistTests(unittest.IsolatedAsyncioTestCase):
    def _app(self):
        app = FastAPI()
        app.include_router(analysis_routes.router)
        return app

    def _private_document(self) -> dict:
        risks = risk_result("unused").model_dump(mode="json")
        return {
            "_id": ObjectId(),
            "contract_id": str(ObjectId()),
            "status": "complete",
            "model": "test-model",
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
            "duration_seconds": 1.5,
            "risks": risks,
            "errors": {},
            "warnings": [],
            "usage": UsageStats(total_tokens=10).model_dump(),
            "last_run": {
                "run_id": "private-run-id",
                "fence": 42,
                "requested_sections": ["risks"],
                "status": "complete",
                "model": "test-model",
                "analyzed_at": datetime.now(timezone.utc).isoformat(),
                "duration_seconds": 1.5,
                "errors": {},
                "usage": UsageStats(total_tokens=10).model_dump(),
            },
            "analysis_run_id": "private-run-id",
            "analysis_fence": 42,
            "analysis_started_at": datetime.now(timezone.utc),
            "analysis_lease_expires_at": datetime.now(timezone.utc),
            "internal_processing_blob": "DO NOT EXPOSE",
        }

    def test_get_analysis_http_response_excludes_internal_fields(self):
        document = self._private_document()
        analysis = analysis_collection([document])
        with patch.object(database, "analysis_collection", analysis):
            with TestClient(self._app()) as client:
                response = client.get(f"/analysis/{document['contract_id'].upper()}")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["contract_id"], document["contract_id"])
        self.assertNotIn("_id", payload)
        self.assertNotIn("analysis_run_id", payload)
        self.assertNotIn("analysis_fence", payload)
        self.assertNotIn("analysis_started_at", payload)
        self.assertNotIn("analysis_lease_expires_at", payload)
        self.assertNotIn("internal_processing_blob", payload)
        self.assertNotIn("run_id", payload["last_run"])
        self.assertNotIn("fence", payload["last_run"])
        self.assertNotIn("DO NOT EXPOSE", response.text)
        self.assertNotIn("private-run-id", response.text)

    def test_post_analysis_http_response_excludes_internal_fields(self):
        oid = ObjectId()
        contracts = FakeCollection([contract_document(oid)])
        analysis = analysis_collection(
            [
                {
                    "_id": ObjectId(),
                    "contract_id": str(oid),
                    "internal_processing_blob": "DO NOT EXPOSE",
                }
            ]
        )
        result = make_analysis(str(oid), risks=risk_result(str(oid)))

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(return_value=result),
            ),
            TestClient(self._app()) as client,
        ):
            response = client.post(
                f"/analysis/analyze/{str(oid).upper()}?types=risks"
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["contract_id"], str(oid))
        for private_key in (
            "_id",
            "analysis_run_id",
            "analysis_fence",
            "analysis_started_at",
            "analysis_lease_expires_at",
        ):
            self.assertNotIn(private_key, payload)
        self.assertNotIn("run_id", payload["last_run"])
        self.assertNotIn("fence", payload["last_run"])
        self.assertNotIn("internal_processing_blob", payload)
        self.assertNotIn("DO NOT EXPOSE", response.text)
        self.assertEqual(payload["last_run"]["requested_sections"], ["risks"])


class PartialMetadataPreservationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.contracts = FakeCollection([contract_document(self.oid)])
        self.old_general = GeneralAnalysis(plain_language_summary="old general")
        self.old_risks = risk_result(
            self.contract_id, severity=Severity.HIGH, rationale="old risks"
        )
        self.old_summary = ContractSummary(overview="old summary")
        self.analysis = analysis_collection(
            [
                {
                    "contract_id": self.contract_id,
                    "general": self.old_general.model_dump(mode="json"),
                    "risks": self.old_risks.model_dump(mode="json"),
                    "summary": self.old_summary.model_dump(mode="json"),
                    "model": "old-model",
                    "status": "partial",
                    "analyzed_at": "2025-01-01T00:00:00Z",
                    "duration_seconds": 9.0,
                    "errors": {
                        "summary": "old summary failure",
                        "risks": "old risk failure",
                    },
                    "warnings": ["old clause warning"],
                    "usage": UsageStats(total_tokens=100).model_dump(),
                }
            ]
        )

    async def _run(self, result: ContractAnalysis, requested: list[AnalysisType]):
        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(return_value=result),
            ),
        ):
            return await analysis_routes.analyze(
                self.contract_id,
                types=requested,
                perspective=None,
            )

    async def test_partial_run_preserves_unrequested_results_and_errors(self):
        result = make_analysis(
            self.contract_id,
            general=GeneralAnalysis(plain_language_summary="new general"),
            status=AnalysisStatus.PARTIAL,
            errors={"risks": "new risk failure"},
            usage=UsageStats(total_tokens=7),
        )
        await self._run(result, [AnalysisType.GENERAL, AnalysisType.RISKS])

        saved = self.analysis.documents[0]
        self.assertEqual(saved["general"]["plain_language_summary"], "new general")
        self.assertEqual(saved["summary"], self.old_summary.model_dump(mode="json"))
        self.assertEqual(saved["risks"], self.old_risks.model_dump(mode="json"))
        self.assertEqual(saved["errors"]["summary"], "old summary failure")
        self.assertEqual(saved["errors"]["risks"], "new risk failure")
        self.assertNotIn("general", saved["errors"])
        self.assertEqual(saved["last_run"]["requested_sections"], ["general", "risks"])
        self.assertEqual(saved["last_run"]["status"], "partial")
        self.assertEqual(saved["last_run"]["errors"], {"risks": "new risk failure"})
        self.assertEqual(saved["last_run"]["usage"]["total_tokens"], 7)
        self.assertEqual(saved["usage"]["total_tokens"], 7)
        self.assertEqual(saved["warnings"], ["old clause warning"])

    async def test_later_successful_partial_run_clears_only_its_own_error(self):
        await self._run(
            make_analysis(
                self.contract_id,
                risks=risk_result(
                    self.contract_id,
                    severity=Severity.CRITICAL,
                    rationale="new risks",
                ),
                usage=UsageStats(total_tokens=3),
            ),
            [AnalysisType.RISKS],
        )

        saved = self.analysis.documents[0]
        self.assertEqual(saved["risks"]["overall_rationale"], "new risks")
        self.assertEqual(saved["general"], self.old_general.model_dump(mode="json"))
        self.assertEqual(saved["summary"], self.old_summary.model_dump(mode="json"))
        self.assertNotIn("risks", saved["errors"])
        self.assertEqual(saved["errors"], {"summary": "old summary failure"})
        self.assertEqual(saved["last_run"]["requested_sections"], ["risks"])
        self.assertEqual(saved["last_run"]["status"], "complete")
        self.assertEqual(saved["last_run"]["errors"], {})
        self.assertEqual(saved["usage"]["total_tokens"], 3)
        self.assertEqual(saved["last_run"]["usage"]["total_tokens"], 3)

    async def test_failed_requested_section_keeps_previous_valid_result(self):
        result = make_analysis(
            self.contract_id,
            summary=ContractSummary(overview="new summary"),
            status=AnalysisStatus.PARTIAL,
            errors={"risks": "quota exhausted"},
        )
        await self._run(result, [AnalysisType.RISKS, AnalysisType.SUMMARY])

        saved = self.analysis.documents[0]
        self.assertEqual(saved["risks"], self.old_risks.model_dump(mode="json"))
        self.assertEqual(saved["summary"]["overview"], "new summary")
        self.assertEqual(saved["errors"]["risks"], "quota exhausted")
        self.assertEqual(saved["last_run"]["errors"], {"risks": "quota exhausted"})
        self.assertEqual(saved["last_run"]["requested_sections"], ["risks", "summary"])


class IndexSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_and_null_contract_ids_are_reported_as_duplicates(self):
        analysis = FakeCollection(
            [
                {"contract_id": None},
                {"contract_id": None},
            ]
        )
        contracts = FakeCollection()
        with self.assertLogs("app.database", level="ERROR"):
            report = await ensure_indexes(contracts, analysis)

        self.assertFalse(report.unique_analysis_index)
        self.assertIn("<missing>", report.duplicate_contract_ids)
        self.assertEqual(len(analysis.documents), 2)

    async def test_partial_unique_index_is_not_accepted_as_protection(self):
        analysis = FakeCollection(
            [{"contract_id": str(ObjectId())}],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                "contract_id_partial": {
                    "key": [("contract_id", 1)],
                    "unique": True,
                    "partialFilterExpression": {"contract_id": {"$exists": True}},
                },
            },
        )
        contracts = FakeCollection()

        report = await ensure_indexes(contracts, analysis)

        self.assertTrue(report.unique_analysis_index)
        self.assertIn(ANALYSIS_INDEX_NAME, analysis.indexes)
        self.assertTrue(analysis.indexes[ANALYSIS_INDEX_NAME]["unique"])
        self.assertIn("contract_id_partial", analysis.indexes)

    async def test_duplicate_key_during_index_creation_returns_unsafe_report(self):
        analysis = FakeCollection([{"contract_id": str(ObjectId())}])
        contracts = FakeCollection()

        original_create = analysis.create_index

        async def duplicate_during_create(keys, **kwargs):
            if kwargs.get("unique"):
                from pymongo.errors import DuplicateKeyError

                raise DuplicateKeyError("duplicate appeared")
            return await original_create(keys, **kwargs)

        analysis.create_index = duplicate_during_create

        with self.assertLogs("app.database", level="ERROR"):
            report = await ensure_indexes(contracts, analysis)

        self.assertFalse(report.unique_analysis_index)
        self.assertIn("duplicate", report.error)


class FilenameIndexConservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_exact_legacy_filename_index_is_dropped(self):
        contracts = FakeCollection(
            index_information={
                "_id_": {"key": [("_id", 1)]},
                "filename_1": {"key": [("filename", 1)]},
                "filename_unique": {"key": [("filename", 1)], "unique": True},
                "filename_partial": {
                    "key": [("filename", 1)],
                    "partialFilterExpression": {"filename": {"$exists": True}},
                },
                "filename_sparse": {"key": [("filename", 1)], "sparse": True},
                "filename_custom": {"key": [("filename", 1)], "name": "custom"},
                "filename_desc": {"key": [("filename", -1)]},
                "unrelated": {"key": [("status", 1)]},
            }
        )
        analysis = analysis_collection()

        report = await ensure_indexes(contracts, analysis)

        self.assertTrue(report.dropped_filename_index)
        self.assertNotIn("filename_1", contracts.indexes)
        for preserved in (
            "filename_unique",
            "filename_partial",
            "filename_sparse",
            "filename_custom",
            "unrelated",
        ):
            self.assertIn(preserved, contracts.indexes)


class NullLeaseHandlingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.now = datetime.now(timezone.utc)

    async def _claim(self, contract: dict):
        contracts = FakeCollection([contract])
        analysis = analysis_collection()
        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            return await analysis_routes._claim_analysis_lock(
                self.contract_id, now=self.now
            )

    async def test_non_in_progress_missing_lease_is_free(self):
        lease = await self._claim(contract_document(self.oid, status="processed"))
        self.assertIsNotNone(lease)

    async def test_non_in_progress_null_lease_is_free(self):
        lease = await self._claim(
            contract_document(
                self.oid,
                status="processed",
                lease_expires_at=None,
            )
        )
        self.assertIsNotNone(lease)

    async def test_non_in_progress_expired_lease_is_reclaimable(self):
        lease = await self._claim(
            contract_document(
                self.oid,
                status="processed",
                lease_expires_at=self.now - timedelta(minutes=5),
            )
        )
        self.assertIsNotNone(lease)

    async def test_in_progress_null_lease_still_requires_manual_recovery(self):
        with self.assertRaises(HTTPException) as raised:
            await self._claim(
                contract_document(
                    self.oid,
                    status="in_progress",
                    lease_expires_at=None,
                )
            )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("legacy", raised.exception.detail.lower())

    async def test_in_progress_missing_lease_still_requires_manual_recovery(self):
        with self.assertRaises(HTTPException) as raised:
            await self._claim(
                contract_document(self.oid, status="in_progress")
            )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("legacy", raised.exception.detail.lower())

    async def test_in_progress_active_lease_is_still_protected(self):
        with self.assertRaises(HTTPException) as raised:
            await self._claim(
                contract_document(
                    self.oid,
                    status="in_progress",
                    lease_expires_at=self.now + timedelta(minutes=5),
                )
            )
        self.assertEqual(raised.exception.status_code, 409)


class HeartbeatCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.contracts = FakeCollection([contract_document(self.oid)])
        self.analysis = analysis_collection()
        self.result = make_analysis(
            self.contract_id, risks=risk_result(self.contract_id)
        )

    async def test_unexpected_heartbeat_error_does_not_skip_lock_release(self):
        async def heartbeat_raises(lease):
            raise RuntimeError("heartbeat exploded")

        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(return_value=self.result),
            ),
            patch.object(
                analysis_routes,
                "_renew_analysis_lock",
                new=heartbeat_raises,
            ),
        ):
            result = await analysis_routes.analyze(
                self.contract_id,
                types=[AnalysisType.RISKS],
                perspective=None,
            )

        self.assertEqual(result.contract_id, self.contract_id)
        self.assertEqual(self.contracts.documents[0]["status"], "processed")
        self.assertNotIn("analysis_run_id", self.contracts.documents[0])
        self.assertNotIn("analysis_run_id", self.analysis.documents[0])

    async def test_heartbeat_error_does_not_replace_original_analysis_error(self):
        async def heartbeat_raises(lease):
            raise RuntimeError("heartbeat exploded")

        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(
                    side_effect=ContractAnalysisError(
                        "all failed", {"risks": "quota exhausted"}
                    )
                ),
            ),
            patch.object(
                analysis_routes,
                "_renew_analysis_lock",
                new=heartbeat_raises,
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                )

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(self.contracts.documents[0]["status"], "failed")
        self.assertNotIn("analysis_run_id", self.contracts.documents[0])
        self.assertNotIn("analysis_run_id", self.analysis.documents[0])

    async def test_heartbeat_detects_ownership_loss_without_extending_new_owner(self):
        deadline = datetime.now(timezone.utc) + timedelta(minutes=5)
        analysis = analysis_collection(
            [
                locked_document(
                    self.contract_id,
                    run_id="new-owner",
                    fence=5,
                    lease_expires_at=deadline,
                )
            ]
        )
        old_lease = analysis_routes.AnalysisLease(
            self.oid, self.contract_id, "old-owner", 4
        )

        with (
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                database,
                "contracts_collection",
                FakeCollection([contract_document(self.oid)]),
            ),
            patch.object(analysis_routes, "ANALYSIS_LEASE_RENEW_INTERVAL", 0.01),
        ):
            await asyncio.wait_for(
                analysis_routes._renew_analysis_lock(old_lease),
                timeout=1,
            )

        self.assertEqual(analysis.documents[0]["analysis_run_id"], "new-owner")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 5)
        self.assertEqual(
            analysis.documents[0]["analysis_lease_expires_at"], deadline
        )

    async def test_cancelled_heartbeat_still_releases_lock(self):
        async def heartbeat_sleeps(lease):
            await asyncio.sleep(3600)

        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", self.analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(return_value=self.result),
            ),
            patch.object(
                analysis_routes,
                "_renew_analysis_lock",
                new=heartbeat_sleeps,
            ),
        ):
            await analysis_routes.analyze(
                self.contract_id,
                types=[AnalysisType.RISKS],
                perspective=None,
            )

        self.assertEqual(self.contracts.documents[0]["status"], "processed")
        self.assertNotIn("analysis_run_id", self.analysis.documents[0])


class DatabaseFailureClassificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)

    async def test_contract_query_failure_is_503_not_409(self):
        class FailingContractFind(FakeCollection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.find_calls = 0

            async def find_one(self, query, projection=None):
                self.find_calls += 1
                if self.find_calls == 2:
                    raise PyMongoError("database unavailable")
                return await super().find_one(query, projection)

        contracts = FailingContractFind([contract_document(self.oid)])
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                )

        self.assertEqual(raised.exception.status_code, 503)
        self.assertNotEqual(raised.exception.status_code, 409)

    async def test_analysis_diagnostic_failure_is_503_not_409(self):
        class FailingAnalysis(FakeCollection):
            async def find_one_and_update(self, *args, **kwargs):
                return None

            async def find_one(self, query, projection=None):
                raise PyMongoError("diagnostic failed")

        analysis = FailingAnalysis(
            [
                locked_document(
                    self.contract_id,
                    run_id="active-run",
                    fence=3,
                    lease_expires_at=datetime.now(timezone.utc)
                    + timedelta(minutes=5),
                )
            ],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                ANALYSIS_INDEX_NAME: {
                    "key": [("contract_id", 1)],
                    "unique": True,
                },
            },
        )
        contracts = FakeCollection([contract_document(self.oid)])

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                )

        self.assertEqual(raised.exception.status_code, 503)
        self.assertNotEqual(raised.exception.status_code, 409)


class PersistenceConsistencyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.contracts = FakeCollection([contract_document(self.oid)])
        self.old_risks = risk_result(
            self.contract_id, severity=Severity.HIGH, rationale="old saved result"
        )
        self.analysis = analysis_collection(
            [
                {
                    "contract_id": self.contract_id,
                    "risks": self.old_risks.model_dump(mode="json"),
                    "status": "complete",
                }
            ]
        )

    async def test_successful_write_with_failed_readback_is_still_success(self):
        class ReadbackFails(FakeCollection):
            async def find_one(self, query, projection=None):
                raise PyMongoError("readback failed")

        analysis = ReadbackFails(
            [
                {
                    "contract_id": self.contract_id,
                    "risks": self.old_risks.model_dump(mode="json"),
                    "status": "complete",
                }
            ],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                ANALYSIS_INDEX_NAME: {
                    "key": [("contract_id", 1)],
                    "unique": True,
                },
            },
        )
        new_risks = risk_result(
            self.contract_id, severity=Severity.CRITICAL, rationale="new saved result"
        )

        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(
                    return_value=make_analysis(
                        self.contract_id, risks=new_risks
                    )
                ),
            ),
        ):
            response = await analysis_routes.analyze(
                self.contract_id,
                types=[AnalysisType.RISKS],
                perspective=None,
            )

        self.assertEqual(response.risks.overall_rationale, "new saved result")
        self.assertEqual(self.contracts.documents[0]["status"], "processed")
        self.assertEqual(
            analysis.documents[0]["risks"]["overall_rationale"],
            "new saved result",
        )

    async def test_genuine_write_failure_is_reported_separately(self):
        class SaveFails(FakeCollection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.and_update_calls = 0

            async def find_one_and_update(self, *args, **kwargs):
                self.and_update_calls += 1
                if self.and_update_calls == 2:
                    raise PyMongoError("write failed")
                return await super().find_one_and_update(*args, **kwargs)

        analysis = SaveFails(
            [
                {
                    "contract_id": self.contract_id,
                    "risks": self.old_risks.model_dump(mode="json"),
                    "status": "complete",
                }
            ],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                ANALYSIS_INDEX_NAME: {
                    "key": [("contract_id", 1)],
                    "unique": True,
                },
            },
        )

        with (
            patch.object(database, "contracts_collection", self.contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(
                analysis_routes,
                "analyze_contract",
                new=AsyncMock(
                    return_value=make_analysis(
                        self.contract_id,
                        risks=risk_result(self.contract_id),
                    )
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes.analyze(
                    self.contract_id,
                    types=[AnalysisType.RISKS],
                    perspective=None,
                )

        self.assertEqual(raised.exception.status_code, 503)
        # An earlier valid analysis still exists, so the contract is not "failed";
        # the failed run is recorded separately for the status endpoint.
        self.assertEqual(self.contracts.documents[0]["status"], "processed")
        self.assertEqual(
            analysis.documents[0]["last_failure"]["message"],
            "Analysis finished but could not be saved.",
        )
        self.assertEqual(
            analysis.documents[0]["risks"]["overall_rationale"],
            "old saved result",
        )


class StartupIndexFailureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await database.close_db()

    async def test_init_db_refuses_to_start_without_unique_analysis_index(self):
        class FakeAdmin:
            async def command(self, command):
                return {"ok": 1}

        class FakeDatabase:
            def __init__(self):
                self.collections = {
                    "contracts": FakeCollection(),
                    "analysis": FakeCollection(),
                }

            def __getitem__(self, name):
                return self.collections[name]

        class FakeClient:
            def __init__(self, uri, **kwargs):
                self.admin = FakeAdmin()
                self.database = FakeDatabase()
                self.closed = False

            def __getitem__(self, name):
                return self.database

            async def close(self):
                self.closed = True

        fake_client = FakeClient("uri")
        settings = Settings(
            _env_file=None,
            mongodb_uri="mongodb://localhost:27017/test",
        )

        with (
            patch.object(database, "get_settings", return_value=settings),
            patch.object(database, "AsyncMongoClient", return_value=fake_client),
            patch.object(
                database,
                "ensure_indexes",
                new=AsyncMock(
                    return_value=database.IndexReport(
                        unique_analysis_index=False,
                        duplicate_contract_ids=["duplicate"],
                    )
                ),
            ),
        ):
            with self.assertRaises(AnalysisIndexError):
                await database.init_db()

        self.assertTrue(fake_client.closed)


class ContractCompatibilityHttpTests(unittest.IsolatedAsyncioTestCase):
    def test_contract_http_response_keeps_public_id_alias_and_hides_secrets(self):
        oid = ObjectId()
        document = {
            "_id": oid,
            "filename": "agreement.pdf",
            "stored_filename": "internal.pdf",
            "file_path": "/private/agreement.pdf",
            "text_content": "PRIVATE CONTRACT TEXT",
            "size_bytes": 123,
            "sha256": "a" * 64,
            "status": "processed",
            "created_at": datetime.now(timezone.utc),
            "analysis_run_id": "secret-run",
            "analysis_fence": 9,
        }
        app = FastAPI()
        app.include_router(contracts_routes.router)
        contracts = FakeCollection([document])

        with patch.object(database, "contracts_collection", contracts):
            with TestClient(app) as client:
                response = client.get(f"/contracts/{oid}")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["id"], str(oid))
        self.assertEqual(payload["_id"], str(oid))
        for secret in (
            "PRIVATE CONTRACT TEXT",
            "/private/agreement.pdf",
            "internal.pdf",
            "secret-run",
        ):
            self.assertNotIn(secret, response.text)
        self.assertNotIn("analysis_fence", response.text)


class AuthoritativeRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)
        self.now = datetime.now(timezone.utc)

    async def test_recovery_keeps_a_valid_active_analysis_lease(self):
        analysis = analysis_collection(
            [
                locked_document(
                    self.contract_id,
                    run_id="active-run",
                    fence=4,
                    lease_expires_at=self.now + timedelta(minutes=5),
                )
            ]
        )
        contracts = FakeCollection(
            [
                contract_document(
                    self.oid,
                    status="in_progress",
                    run_id="active-run",
                    fence=4,
                    lease_expires_at=self.now - timedelta(seconds=1),
                )
            ]
        )

        report = await recover_stale_analysis_locks(contracts, analysis, now=self.now)

        self.assertEqual(report.active_leases, 1)
        self.assertEqual(report.recovered, 0)
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "active-run")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 4)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertEqual(contracts.documents[0]["analysis_run_id"], "active-run")

    async def test_recovery_invalidates_expired_run_but_preserves_fence(self):
        analysis = analysis_collection(
            [
                locked_document(
                    self.contract_id,
                    run_id="expired-run",
                    fence=7,
                    lease_expires_at=self.now - timedelta(minutes=1),
                )
            ]
        )
        contracts = FakeCollection(
            [
                contract_document(
                    self.oid,
                    status="in_progress",
                    run_id="expired-run",
                    fence=7,
                    lease_expires_at=self.now - timedelta(minutes=1),
                )
            ]
        )

        report = await recover_stale_analysis_locks(contracts, analysis, now=self.now)

        self.assertGreaterEqual(report.recovered, 1)
        self.assertNotIn("analysis_run_id", analysis.documents[0])
        self.assertNotIn("analysis_lease_expires_at", analysis.documents[0])
        self.assertEqual(analysis.documents[0]["analysis_fence"], 7)
        self.assertEqual(contracts.documents[0]["status"], "failed")

        stale_lease = analysis_routes.AnalysisLease(
            self.oid, self.contract_id, "expired-run", 7
        )
        with patch.object(database, "analysis_collection", analysis):
            with self.assertRaises(analysis_routes.AnalysisLeaseLost):
                await analysis_routes._save_analysis(
                    stale_lease,
                    make_analysis(
                        self.contract_id, risks=risk_result(self.contract_id)
                    ),
                    [AnalysisType.RISKS],
                    now=self.now,
                )

        # A new run receives a strictly newer fence after recovery.
        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            new_lease = await analysis_routes._claim_analysis_lock(
                self.contract_id, now=self.now
            )
        self.assertGreater(new_lease.fence, 7)
