"""Focused tests proving lease decisions use MongoDB time, not app time."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from bson import ObjectId
from fastapi import HTTPException

from app import database
from app.database import ANALYSIS_INDEX_NAME, recover_stale_analysis_locks
from app.routes import analysis as analysis_routes
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ContractAnalysis,
    RiskAssessment,
    Severity,
    UsageStats,
)
from tests.fakes import FakeCollection


SERVER_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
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


def contract_document(
    oid: ObjectId,
    *,
    status: str = "uploaded",
    lease_expires_at: datetime | None = None,
    run_id: str | None = None,
    fence: int | None = None,
) -> dict:
    document = {
        "_id": oid,
        "filename": "contract.txt",
        "text_content": CONTRACT_TEXT,
        "status": status,
    }
    if lease_expires_at is not None:
        document["analysis_lease_expires_at"] = lease_expires_at
    if run_id is not None:
        document["analysis_run_id"] = run_id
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
            lease = await analysis_routes._claim_analysis_lock(
                self.contract_id,
                # An application-clock override must not affect acquisition.
                now=SERVER_NOW + timedelta(days=1),
            )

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
            SERVER_NOW + timedelta(seconds=analysis_routes.ANALYSIS_LEASE_SECONDS),
        )
        self.assertEqual(
            contracts.documents[0]["analysis_lease_expires_at"],
            stored["analysis_lease_expires_at"],
        )

    async def test_application_clock_override_cannot_expire_active_contract_lease(self):
        contracts = self._contracts(
            contract_document(
                self.oid,
                status="in_progress",
                run_id="active-run",
                fence=3,
                lease_expires_at=SERVER_NOW + timedelta(minutes=5),
            )
        )
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            with self.assertRaises(HTTPException) as raised:
                await analysis_routes._claim_analysis_lock(
                    self.contract_id,
                    now=SERVER_NOW + timedelta(days=1),
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(analysis.documents, [])

    async def test_save_requires_server_time_active_lease_not_app_clock(self):
        contracts = self._contracts(contract_document(self.oid))
        analysis = analysis_collection()

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
        ):
            lease = await analysis_routes._claim_analysis_lock(self.contract_id)

            saved = await analysis_routes._save_analysis(
                lease,
                make_analysis(self.contract_id, "active server lease"),
                [AnalysisType.RISKS],
                # A future app clock must not extend an expired server lease.
                now=SERVER_NOW + timedelta(days=1),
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
            with self.assertRaises(analysis_routes.AnalysisLeaseLost):
                await analysis_routes._save_analysis(
                    lease,
                    make_analysis(self.contract_id, "stale app clock"),
                    [AnalysisType.RISKS],
                    # A past app clock must not make the expired server lease valid.
                    now=SERVER_NOW - timedelta(days=1),
                )

    async def test_heartbeat_renewal_uses_server_now_pipeline(self):
        old_deadline = SERVER_NOW + timedelta(seconds=60)
        contracts = self._contracts(
            contract_document(
                self.oid,
                status="in_progress",
                run_id="renew-run",
                fence=2,
                lease_expires_at=old_deadline,
            )
        )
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
        lease = analysis_routes.AnalysisLease(
            self.oid, self.contract_id, "renew-run", 2
        )

        with (
            patch.object(database, "contracts_collection", contracts),
            patch.object(database, "analysis_collection", analysis),
            patch.object(analysis_routes, "ANALYSIS_LEASE_RENEW_INTERVAL", 0.01),
        ):
            task = asyncio.create_task(
                analysis_routes._renew_analysis_lock(lease)
            )
            await asyncio.sleep(0.05)
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        self.assertGreater(
            analysis.documents[0]["analysis_lease_expires_at"], old_deadline
        )
        self.assertGreater(
            contracts.documents[0]["analysis_lease_expires_at"], old_deadline
        )
        self.assertTrue(analysis.pipeline_update_calls)
        self.assertTrue(contracts.pipeline_update_calls)
        for _, pipeline, _ in analysis.pipeline_update_calls:
            self.assertIn("$$NOW", str(pipeline))
        for _, pipeline, _ in contracts.pipeline_update_calls:
            self.assertIn("$$NOW", str(pipeline))

    async def test_recovery_ignores_future_application_clock_for_active_lease(self):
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
        contracts = self._contracts(
            contract_document(
                self.oid,
                status="in_progress",
                run_id="active-run",
                fence=4,
                lease_expires_at=SERVER_NOW - timedelta(seconds=1),
            )
        )

        report = await recover_stale_analysis_locks(
            contracts,
            analysis,
            now=SERVER_NOW + timedelta(days=1),
        )

        self.assertEqual(report.active_leases, 1)
        self.assertEqual(report.recovered, 0)
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "active-run")
        self.assertEqual(analysis.documents[0]["analysis_fence"], 4)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertEqual(contracts.documents[0]["analysis_run_id"], "active-run")

    async def test_recovery_ignores_past_application_clock_for_expired_lease(self):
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
        contracts = self._contracts(
            contract_document(
                self.oid,
                status="in_progress",
                run_id="expired-run",
                fence=9,
                lease_expires_at=SERVER_NOW - timedelta(minutes=1),
            )
        )

        report = await recover_stale_analysis_locks(
            contracts,
            analysis,
            now=SERVER_NOW - timedelta(days=1),
        )

        self.assertGreaterEqual(report.recovered, 1)
        self.assertNotIn("analysis_run_id", analysis.documents[0])
        self.assertNotIn("analysis_lease_expires_at", analysis.documents[0])
        self.assertEqual(analysis.documents[0]["analysis_fence"], 9)
        self.assertEqual(contracts.documents[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
