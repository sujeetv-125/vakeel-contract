import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from pydantic import ValidationError

from app import database
from app.config import Settings
from app.database import (
    ANALYSIS_INDEX_NAME,
    CONTRACTS_CREATED_AT_INDEX,
    CONTRACTS_OWNER_SHA256_INDEX,
    CONTRACTS_SHA256_INDEX,
    IndexReport,
    LockRecoveryReport,
    ensure_indexes,
    recover_stale_analysis_locks,
)
from tests.fakes import FakeCollection


class IndexMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_unique_analysis_index_and_contract_indexes_are_created(self):
        analysis_id = str(ObjectId())
        contracts = FakeCollection(
            index_information={
                "_id_": {"key": [("_id", 1)]},
                "filename_1": {"key": [("filename", 1)]},
                CONTRACTS_OWNER_SHA256_INDEX: {
                    "key": [("owner_id", 1), ("sha256", 1)],
                },
            }
        )
        analysis = FakeCollection(
            [{"contract_id": analysis_id}],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                "contract_id_1": {"key": [("contract_id", 1)]},
            },
        )

        report = await ensure_indexes(contracts, analysis)

        self.assertIsInstance(report, IndexReport)
        self.assertTrue(report.unique_analysis_index)
        self.assertTrue(report.dropped_filename_index)
        self.assertEqual(report.duplicate_contract_ids, [])

        self.assertIn(ANALYSIS_INDEX_NAME, analysis.indexes)
        self.assertTrue(analysis.indexes[ANALYSIS_INDEX_NAME].get("unique"))
        self.assertNotIn("contract_id_1", analysis.indexes)
        self.assertNotIn("filename_1", contracts.indexes)
        self.assertIn(CONTRACTS_CREATED_AT_INDEX, contracts.indexes)
        self.assertIn(CONTRACTS_SHA256_INDEX, contracts.indexes)
        self.assertTrue(contracts.indexes[CONTRACTS_OWNER_SHA256_INDEX].get("unique"))

    async def test_duplicate_analysis_documents_block_unique_index_safely(self):
        duplicate_id = "duplicate-contract"
        contracts = FakeCollection()
        analysis = FakeCollection(
            [
                {"contract_id": duplicate_id, "risks": {"value": "first"}},
                {"contract_id": duplicate_id, "risks": {"value": "second"}},
            ],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                "contract_id_1": {"key": [("contract_id", 1)]},
            },
        )

        with self.assertLogs("app.database", level="ERROR") as captured:
            report = await ensure_indexes(contracts, analysis)

        self.assertFalse(report.unique_analysis_index)
        self.assertEqual(report.duplicate_contract_ids, [duplicate_id])
        self.assertIn(ANALYSIS_INDEX_NAME, " ".join(captured.output))
        self.assertNotIn(ANALYSIS_INDEX_NAME, analysis.indexes)
        self.assertEqual(len(analysis.documents), 2)
        self.assertEqual(
            [document["risks"]["value"] for document in analysis.documents],
            ["first", "second"],
        )
        self.assertIn("contract_id_1", analysis.indexes)

    async def test_existing_unique_index_is_idempotent(self):
        contracts = FakeCollection()
        analysis = FakeCollection(
            [{"contract_id": "one"}],
            index_information={
                "_id_": {"key": [("_id", 1)]},
                ANALYSIS_INDEX_NAME: {
                    "key": [("contract_id", 1)],
                    "unique": True,
                },
            },
        )

        report = await ensure_indexes(contracts, analysis)

        self.assertTrue(report.unique_analysis_index)
        self.assertEqual(analysis.aggregate_calls, [])
        self.assertEqual(analysis.drop_index_calls, [])


class LockRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_recovery_handles_expired_active_and_rerun_locks(self):
        now = datetime.now(timezone.utc)

        expired_id = ObjectId()
        rerun_expired_id = ObjectId()
        active_id = ObjectId()
        completed_id = ObjectId()

        contracts = FakeCollection(
            [
                {"_id": expired_id, "status": "in_progress"},
                {"_id": rerun_expired_id, "status": "in_progress"},
                {"_id": active_id, "status": "in_progress"},
                {"_id": completed_id, "status": "processed"},
            ]
        )
        analysis = FakeCollection(
            [
                {
                    "_id": ObjectId(),
                    "contract_id": str(expired_id),
                    "analysis_run_id": "expired-run",
                    "analysis_fence": 3,
                    "analysis_started_at": now - timedelta(minutes=10),
                    "analysis_lease_expires_at": now - timedelta(minutes=5),
                },
                {
                    "_id": ObjectId(),
                    "contract_id": str(rerun_expired_id),
                    "risks": {"overall_risk_level": "low"},
                    "analysis_run_id": "rerun-expired",
                    "analysis_fence": 5,
                    "analysis_started_at": now - timedelta(minutes=10),
                    "analysis_lease_expires_at": now - timedelta(minutes=5),
                },
                {
                    "_id": ObjectId(),
                    "contract_id": str(active_id),
                    "analysis_run_id": "active-run",
                    "analysis_fence": 2,
                    "analysis_started_at": now,
                    "analysis_lease_expires_at": now + timedelta(minutes=5),
                },
            ]
        )

        report = await recover_stale_analysis_locks(contracts, analysis)

        self.assertIsInstance(report, LockRecoveryReport)
        self.assertGreaterEqual(report.recovered, 2)
        self.assertEqual(report.active_leases, 1)

        contract_docs = {doc["_id"]: doc for doc in contracts.documents}
        analysis_docs = {doc["contract_id"]: doc for doc in analysis.documents}

        self.assertEqual(contract_docs[expired_id]["status"], "failed")
        self.assertNotIn("analysis_run_id", analysis_docs[str(expired_id)])
        self.assertEqual(analysis_docs[str(expired_id)]["analysis_fence"], 3)

        # Contract with existing results recovers back to "processed", not "failed".
        self.assertEqual(contract_docs[rerun_expired_id]["status"], "processed")
        self.assertNotIn("analysis_run_id", analysis_docs[str(rerun_expired_id)])

        self.assertEqual(contract_docs[active_id]["status"], "in_progress")
        self.assertEqual(analysis_docs[str(active_id)]["analysis_run_id"], "active-run")
        self.assertEqual(contract_docs[completed_id]["status"], "processed")

    async def test_recovery_does_not_clear_a_renewed_lease(self):
        now = datetime.now(timezone.utc)
        oid = ObjectId()
        contracts = FakeCollection([{"_id": oid, "status": "in_progress"}])
        analysis = FakeCollection(
            [
                {
                    "_id": ObjectId(),
                    "contract_id": str(oid),
                    "analysis_run_id": "run",
                    "analysis_fence": 1,
                    "analysis_lease_expires_at": now - timedelta(seconds=1),
                }
            ]
        )

        original_find = analysis.find

        def find_then_renew(query, projection=None):
            analysis.documents[0]["analysis_lease_expires_at"] = now + timedelta(minutes=5)
            return original_find(query, projection)

        analysis.find = find_then_renew

        report = await recover_stale_analysis_locks(contracts, analysis)

        self.assertEqual(report.recovered, 0)
        self.assertEqual(report.active_leases, 1)
        self.assertEqual(contracts.documents[0]["status"], "in_progress")
        self.assertEqual(analysis.documents[0]["analysis_run_id"], "run")


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await database.close_db()

    async def test_init_db_uses_settings_ping_indexes_and_recovery(self):
        settings = Settings(
            _env_file=None,
            mongodb_uri="mongodb://localhost:27017/test",
        )

        class FakeAdmin:
            def __init__(self):
                self.commands = []

            async def command(self, command):
                self.commands.append(command)
                return {"ok": 1}

        class FakeDatabase:
            def __init__(self):
                self.collections = {}

            def __getitem__(self, name):
                if name not in self.collections:
                    self.collections[name] = FakeCollection()
                return self.collections[name]

        class FakeClient:
            def __init__(self, uri, **kwargs):
                self.uri = uri
                self.kwargs = kwargs
                self.admin = FakeAdmin()
                self.database = FakeDatabase()
                self.closed = False

            def __getitem__(self, name):
                return self.database

            async def close(self):
                self.closed = True

        fake_client = FakeClient("uri")

        with (
            patch.object(database, "get_settings", return_value=settings),
            patch.object(database, "AsyncMongoClient", return_value=fake_client),
            patch.object(
                database,
                "ensure_indexes",
                new=AsyncMock(return_value=IndexReport(unique_analysis_index=True)),
            ) as ensure_mock,
            patch.object(
                database,
                "recover_stale_analysis_locks",
                new=AsyncMock(
                    return_value=LockRecoveryReport(recovered=2, active_leases=0)
                ),
            ) as recovery_mock,
        ):
            await database.init_db()

        self.assertEqual(fake_client.admin.commands, ["ping"])
        ensure_mock.assert_awaited_once()
        recovery_mock.assert_awaited_once()
        self.assertEqual(database.get_contracts_collection(), fake_client.database["contracts"])

        await database.close_db()
        self.assertTrue(fake_client.closed)

    async def test_invalid_configuration_fails_before_connecting(self):
        try:
            Settings(
                _env_file=None,
                mongodb_uri="mongodb://localhost:27017/test",
                gemini_rpm="five",
            )
        except ValidationError as exc:
            validation_error = exc
        else:  # pragma: no cover
            self.fail("Invalid GEMINI_RPM should fail validation")

        with (
            patch.object(database, "get_settings", side_effect=validation_error),
            patch.object(database, "AsyncMongoClient") as client_mock,
        ):
            with self.assertRaises(ValidationError):
                await database.init_db()

        client_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
