"""Real MongoDB integration tests for fenced analysis leases and unique indexes.

Skipped unless ``VAKEEL_TEST_MONGODB_URI`` points at a disposable MongoDB instance.

Example:
    ./tests/run_mongodb_integration.sh
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
import unittest
import uuid

from bson import ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError, InvalidOperation

from app import database as database_module
from app.database import ensure_indexes, recover_stale_analysis_locks
from app.repository import analysis as analysis_repo
from app.repository.analysis import AnalysisLease
from app.service.errors import AnalysisConflictError, AnalysisLeaseLost
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ContractAnalysis,
    ContractSummary,
    RiskAssessment,
    Severity,
    UsageStats,
)


TEST_URI = os.environ.get("VAKEEL_TEST_MONGODB_URI")
TEST_DB_PREFIX = "vakeel_lease_it_"


def make_analysis(
    contract_id: str,
    rationale: str,
    *,
    summary: ContractSummary | None = None,
) -> ContractAnalysis:
    return ContractAnalysis(
        contract_id=contract_id,
        model="integration-test-model",
        status=AnalysisStatus.COMPLETE,
        analyzed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        duration_seconds=0.1,
        risks=RiskAssessment(
            risks=[],
            overall_risk_level=Severity.LOW,
            overall_rationale=rationale,
        ),
        summary=summary,
        errors={},
        warnings=[],
        usage=UsageStats(total_tokens=1),
    )


@unittest.skipUnless(
    TEST_URI,
    "set VAKEEL_TEST_MONGODB_URI to a disposable MongoDB instance",
)
class MongoLeaseIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = AsyncMongoClient(TEST_URI, serverSelectionTimeoutMS=5000)
        self.db_name = TEST_DB_PREFIX + uuid.uuid4().hex
        self.database = self.client[self.db_name]
        self.contracts = self.database["contracts"]
        self.analysis = self.database["analysis"]

        self._original_contracts = database_module.contracts_collection
        self._original_analysis = database_module.analysis_collection
        database_module.contracts_collection = self.contracts
        database_module.analysis_collection = self.analysis

        report = await ensure_indexes(self.contracts, self.analysis)
        self.assertTrue(report.unique_analysis_index)

    async def asyncTearDown(self):
        database_module.contracts_collection = self._original_contracts
        database_module.analysis_collection = self._original_analysis
        try:
            await self.client.drop_database(self.db_name)
        finally:
            await self.client.close()

    async def _insert_contract(self) -> ObjectId:
        oid = ObjectId()
        await self.contracts.insert_one(
            {
                "_id": oid,
                "status": "uploaded",
                "filename": "integration.txt",
                "text_content": "Integration test contract body.",
            }
        )
        return oid

    async def _expire_lease(self, contract_id: str) -> None:
        expired = {"$subtract": ["$$NOW", 1000]}
        await self.analysis.update_one(
            {"contract_id": contract_id},
            [{"$set": {"analysis_lease_expires_at": expired}}],
        )

    async def test_atomic_claim_pipeline_fence_and_expired_takeover(self):
        oid = await self._insert_contract()
        contract_id = str(oid)

        first = await analysis_repo.claim_lease(oid)
        self.assertEqual(first.fence, 1)

        with self.assertRaises(AnalysisConflictError):
            await analysis_repo.claim_lease(oid)

        stored = await self.analysis.find_one({"contract_id": contract_id})
        self.assertEqual(stored["analysis_run_id"], first.run_id)
        self.assertEqual(stored["analysis_fence"], 1)
        self.assertIsInstance(stored["analysis_started_at"], datetime)
        self.assertIsInstance(stored["analysis_lease_expires_at"], datetime)

        stored_contract = await self.contracts.find_one({"_id": oid})
        self.assertEqual(stored_contract["status"], "in_progress")
        self.assertNotIn("analysis_run_id", stored_contract)
        self.assertNotIn("analysis_lease_expires_at", stored_contract)

        await self._expire_lease(contract_id)
        second = await analysis_repo.claim_lease(oid)
        self.assertEqual(second.fence, 2)
        self.assertNotEqual(second.run_id, first.run_id)

        stored = await self.analysis.find_one({"contract_id": contract_id})
        self.assertEqual(stored["analysis_run_id"], second.run_id)
        self.assertEqual(stored["analysis_fence"], 2)
        self.assertEqual(await self.analysis.count_documents({}), 1)

    async def test_two_competing_initial_claims_allow_exactly_one_run(self):
        for _ in range(5):
            oid = await self._insert_contract()
            contract_id = str(oid)

            results = await asyncio.gather(
                analysis_repo.claim_lease(oid),
                analysis_repo.claim_lease(oid),
                return_exceptions=True,
            )

            successes = [
                result for result in results if isinstance(result, AnalysisLease)
            ]
            conflicts = [
                result for result in results if isinstance(result, AnalysisConflictError)
            ]
            self.assertEqual(len(successes), 1)
            self.assertEqual(len(conflicts), 1)

            stored = await self.analysis.find_one({"contract_id": contract_id})
            self.assertEqual(stored["analysis_run_id"], successes[0].run_id)
            self.assertEqual(stored["analysis_fence"], 1)
            self.assertEqual(
                await self.analysis.count_documents({"contract_id": contract_id}),
                1,
            )

    async def test_old_run_cannot_persist_or_release_after_new_run_takes_over(self):
        oid = await self._insert_contract()
        contract_id = str(oid)

        old_lease = await analysis_repo.claim_lease(oid)
        await self._expire_lease(contract_id)
        new_lease = await analysis_repo.claim_lease(oid)
        self.assertGreater(new_lease.fence, old_lease.fence)

        saved = await analysis_repo.save_analysis(
            new_lease,
            make_analysis(contract_id, "new run result"),
            [AnalysisType.RISKS],
        )
        self.assertEqual(saved["risks"]["overall_rationale"], "new run result")

        with self.assertRaises(AnalysisLeaseLost):
            await analysis_repo.save_analysis(
                old_lease,
                make_analysis(contract_id, "stale run result"),
                [AnalysisType.RISKS],
            )

        stored = await self.analysis.find_one({"contract_id": contract_id})
        self.assertEqual(stored["risks"]["overall_rationale"], "new run result")
        self.assertEqual(stored["analysis_run_id"], new_lease.run_id)
        self.assertEqual(stored["analysis_fence"], new_lease.fence)

        self.assertFalse(await analysis_repo.release_lease(old_lease, "processed"))
        stored = await self.analysis.find_one({"contract_id": contract_id})
        self.assertEqual(stored["analysis_run_id"], new_lease.run_id)

        self.assertTrue(await analysis_repo.release_lease(new_lease, "processed"))
        stored = await self.analysis.find_one({"contract_id": contract_id})
        self.assertNotIn("analysis_run_id", stored)
        self.assertNotIn("analysis_lease_expires_at", stored)
        self.assertEqual(stored["analysis_fence"], new_lease.fence)

    async def test_partial_persistence_survives_lease_takeover(self):
        oid = await self._insert_contract()
        contract_id = str(oid)

        first = await analysis_repo.claim_lease(oid)
        await analysis_repo.save_analysis(
            first,
            make_analysis(contract_id, "first run risks"),
            [AnalysisType.RISKS],
        )
        await self._expire_lease(contract_id)

        second = await analysis_repo.claim_lease(oid)
        saved = await analysis_repo.save_analysis(
            second,
            make_analysis(
                contract_id,
                "unused",
                summary=ContractSummary(overview="second run summary"),
            ),
            [AnalysisType.SUMMARY],
        )

        self.assertEqual(saved["risks"]["overall_rationale"], "first run risks")
        self.assertEqual(saved["summary"]["overview"], "second run summary")
        self.assertEqual(saved["last_run"]["run_id"], second.run_id)

    async def test_unique_contract_id_and_owner_sha256_indexes(self):
        indexes = await self.analysis.index_information()
        unique_indexes = [
            info
            for info in indexes.values()
            if info.get("unique") and info.get("key") == [("contract_id", 1)]
        ]
        self.assertEqual(len(unique_indexes), 1)

        contract_id = str(ObjectId())
        await self.analysis.insert_one({"contract_id": contract_id})
        with self.assertRaises(DuplicateKeyError):
            await self.analysis.insert_one({"contract_id": contract_id})

        # Partial unique index on contracts(owner_id, sha256) blocks duplicates for same owner
        # while allowing different owners to upload identical content.
        digest = "b" * 64
        await self.contracts.insert_one({"owner_id": "owner-a", "sha256": digest})
        await self.contracts.insert_one({"owner_id": "owner-b", "sha256": digest})
        with self.assertRaises(DuplicateKeyError):
            await self.contracts.insert_one({"owner_id": "owner-a", "sha256": digest})

    async def test_recovery_keeps_valid_active_lease(self):
        oid = await self._insert_contract()
        contract_id = str(oid)
        await self.analysis.update_one(
            {"contract_id": contract_id},
            [
                {
                    "$set": {
                        "analysis_run_id": "active-run",
                        "analysis_fence": 4,
                        "analysis_started_at": "$$NOW",
                        "analysis_lease_expires_at": {
                            "$add": ["$$NOW", 300000]
                        },
                    }
                }
            ],
            upsert=True,
        )
        await self.contracts.update_one(
            {"_id": oid},
            {"$set": {"status": "in_progress"}},
        )

        report = await recover_stale_analysis_locks(self.contracts, self.analysis)

        stored_analysis = await self.analysis.find_one({"contract_id": contract_id})
        self.assertEqual(stored_analysis["analysis_run_id"], "active-run")
        self.assertEqual(stored_analysis["analysis_fence"], 4)
        self.assertIn("analysis_lease_expires_at", stored_analysis)
        self.assertEqual(report.active_leases, 1)
        self.assertEqual(report.recovered, 0)

        stored_contract = await self.contracts.find_one({"_id": oid})
        self.assertEqual(stored_contract["status"], "in_progress")

    async def test_recovery_invalidates_expired_run_and_preserves_fence(self):
        oid = await self._insert_contract()
        contract_id = str(oid)
        await self.analysis.update_one(
            {"contract_id": contract_id},
            [
                {
                    "$set": {
                        "analysis_run_id": "expired-run",
                        "analysis_fence": 7,
                        "analysis_started_at": "$$NOW",
                        "analysis_lease_expires_at": {
                            "$subtract": ["$$NOW", 60000]
                        },
                    }
                }
            ],
            upsert=True,
        )
        await self.contracts.update_one(
            {"_id": oid},
            {"$set": {"status": "in_progress"}},
        )

        report = await recover_stale_analysis_locks(self.contracts, self.analysis)
        self.assertGreaterEqual(report.recovered, 1)

        stored_analysis = await self.analysis.find_one({"contract_id": contract_id})
        self.assertNotIn("analysis_run_id", stored_analysis)
        self.assertNotIn("analysis_lease_expires_at", stored_analysis)
        self.assertEqual(stored_analysis["analysis_fence"], 7)

        stored_contract = await self.contracts.find_one({"_id": oid})
        self.assertEqual(stored_contract["status"], "failed")

        stale_lease = AnalysisLease(
            oid=oid,
            contract_id=contract_id,
            run_id="expired-run",
            fence=7,
        )
        with self.assertRaises(AnalysisLeaseLost):
            await analysis_repo.save_analysis(
                stale_lease,
                make_analysis(contract_id, "stale result"),
                [AnalysisType.RISKS],
            )

        new_lease = await analysis_repo.claim_lease(oid)
        self.assertGreater(new_lease.fence, 7)

    async def test_async_mongo_client_cursor_and_shutdown(self):
        collection = self.database["cursor_probe"]
        await collection.insert_one({"_id": "a", "value": 1})
        await collection.insert_one({"_id": "b", "value": 2})

        cursor = await collection.aggregate(
            [{"$match": {}}, {"$sort": {"_id": 1}}]
        )
        self.assertTrue(hasattr(cursor, "__aiter__"))
        documents = [document async for document in cursor]
        self.assertEqual([document["_id"] for document in documents], ["a", "b"])
        self.assertEqual(await cursor.to_list(length=None), [])

        extra_client = AsyncMongoClient(TEST_URI, serverSelectionTimeoutMS=5000)
        try:
            await extra_client.admin.command("ping")
            found = await extra_client[self.db_name]["cursor_probe"].find_one(
                {"_id": "a"}
            )
            self.assertEqual(found["value"], 1)
        finally:
            await extra_client.close()

        with self.assertRaises(InvalidOperation):
            await extra_client.admin.command("ping")


if __name__ == "__main__":
    unittest.main()
