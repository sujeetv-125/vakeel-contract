"""Focused tests proving lease decisions use MongoDB time ($$NOW), not app time."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from bson import ObjectId

from app import database
from app.database import ANALYSIS_INDEX_NAME, recover_stale_analysis_locks
from app.repository import analysis as analysis_repo
from app.repository.analysis import AnalysisLease
from app.service import analysis_service
from app.service.errors import AnalysisConflictError, AnalysisLeaseLost
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ContractAnalysis,
    RiskAssessment,
    Severity,
    UsageStats,
)
from tests.fakes import FakeCollection


# Deliberately far from host wall-clock time to prove app clocks are never compared.
SERVER_NOW = datetime(2035, 6, 1, 12, 0, tzinfo=timezone.utc)
CONTRACT_TEXT = "A sufficiently long contract body for lease tests. " * 3


def make_analysis(contract_id: str, rationale: str) -> ContractAnalysis:
    return ContractAnalysis(
        contract_id=contract_id,
        model="server-time-test",
        status=AnalysisStatus.COMPLETE,
        analyzed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        duration_seconds=0.1,
        risks=RiskAssessment(
            risks=[],
            overall_risk_level=Severity.LOW,
            overall_rationale=rationale,
        ),
        errors={},
        warnings=[],
        usage=UsageStats(total_tokens=1),
    )


def contract_document(oid: ObjectId, *, status: str = "uploaded") -> dict:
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
        server_now=SERVER_NOW,
    )


class ServerTimeLeaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.oid = ObjectId()
        self.contract_id = str(self.oid)

    def _contracts(self, *documents: dict) -> FakeCollection:
        return FakeCollection(list(documents), server_now=SERVER_NOW)

    async def test_claim_generates_timestamps_with_server_now_pipeline(self):
        contracts = self._contracts(contract_document(self.oid))
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            lease = await analysis_repo.claim_lease(self.oid)

        self.assertEqual(lease.fence, 1)
        claim_filter, pipeline, upsert = analysis.pipeline_update_calls[0]
        self.assertEqual(claim_filter, {"contract_id": self.contract_id})
        self.assertTrue(upsert)
        self.assertIn("$$NOW", str(pipeline))
        self.assertIn("$cond", str(pipeline))
        self.assertIn("$add", str(pipeline))

        stored = analysis.documents[0]
        self.assertEqual(stored["analysis_run_id"], lease.run_id)
        self.assertGreater(stored["analysis_lease_expires_at"], SERVER_NOW)
        self.assertLessEqual(
            stored["analysis_lease_expires_at"],
            SERVER_NOW + timedelta(seconds=analysis_repo.ANALYSIS_LEASE_SECONDS),
        )
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertNotIn("analysis_lease_expires_at", contracts.documents[0])

    async def test_active_server_lease_blocks_claim_regardless_of_host_clock(self):
        contracts = self._contracts(contract_document(self.oid, status="in_progress"))
        analysis = analysis_collection(
            [
                {
                    "contract_id": self.contract_id,
                    "analysis_run_id": "active-run",
                    "analysis_fence": 3,
                    "analysis_started_at": SERVER_NOW,
                    "analysis_lease_expires_at": SERVER_NOW + timedelta(minutes=5),
                }
            ]
        )

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            with self.assertRaises(AnalysisConflictError):
                await analysis_repo.claim_lease(self.oid)

        self.assertEqual(analysis.documents[0]["analysis_run_id"], "active-run")

    async def test_save_requires_server_time_active_lease(self):
        contracts = self._contracts(contract_document(self.oid))
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            lease = await analysis_repo.claim_lease(self.oid)

            saved = await analysis_repo.save_analysis(
                lease,
                make_analysis(self.contract_id, "active server lease"),
                [AnalysisType.RISKS],
            )
            self.assertEqual(
                saved["risks"]["overall_rationale"], "active server lease"
            )

            save_query, _, _ = analysis.update_calls[-1]
            self.assertIn("$expr", save_query)
            self.assertIn("$$NOW", str(save_query))

            analysis.documents[0]["analysis_lease_expires_at"] = (
                SERVER_NOW - timedelta(seconds=1)
            )
            with self.assertRaises(AnalysisLeaseLost):
                await analysis_repo.save_analysis(
                    lease,
                    make_analysis(self.contract_id, "expired server lease"),
                    [AnalysisType.RISKS],
                )

    async def test_heartbeat_renewal_uses_server_now_pipeline(self):
        old_deadline = SERVER_NOW + timedelta(seconds=60)
        analysis = analysis_collection(
            [
                {
                    "contract_id": self.contract_id,
                    "analysis_run_id": "renew-run",
                    "analysis_fence": 2,
                    "analysis_started_at": SERVER_NOW,
                    "analysis_lease_expires_at": old_deadline,
                }
            ]
        )
        lease = AnalysisLease(self.oid, self.contract_id, "renew-run", 2)

        with (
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
        self.assertTrue(analysis.pipeline_update_calls)
        for _, pipeline, _ in analysis.pipeline_update_calls:
            self.assertIn("$$NOW", str(pipeline))

    async def test_recovery_keeps_active_server_lease(self):
        analysis = analysis_collection(
            [
                {
                    "_id": ObjectId(),
                    "contract_id": self.contract_id,
                    "analysis_run_id": "active-run",
                    "analysis_fence": 4,
                    "analysis_started_at": SERVER_NOW,
                    "analysis_lease_expires_at": SERVER_NOW + timedelta(minutes=5),
                }
            ]
        )
        contracts = self._contracts(contract_document(self.oid, status="in_progress"))

        report = await recover_stale_analysis_locks(contracts, analysis)

        self.assertEqual(report.active_leases, 1)
        self.assertEqual(report.recovered, 0)
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "active-run")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 4)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")

    async def test_recovery_clears_expired_server_lease(self):
        analysis = analysis_collection(
            [
                {
                    "_id": ObjectId(),
                    "contract_id": self.contract_id,
                    "analysis_run_id": "expired-run",
                    "analysis_fence": 9,
                    "analysis_started_at": SERVER_NOW,
                    "analysis_lease_expires_at": SERVER_NOW - timedelta(minutes=1),
                }
            ]
        )
        contracts = self._contracts(contract_document(self.oid, status="in_progress"))

        report = await recover_stale_analysis_locks(contracts, analysis)

        self.assertGreaterEqual(report.recovered, 1)
        self.assertNotIn("analysis_run_id", analysis.documents[0])
        self.assertNotIn("analysis_lease_expires_at", analysis.documents[0])
        self.assertEqual(analysis.documents[0]["analysis_fence"], 9)
        self.assertEqual(contracts.documents[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
