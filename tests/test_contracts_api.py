import hashlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from bson import ObjectId
from starlette.datastructures import UploadFile

from app import database
from app.models import ContractListResponse, ContractPublic, ContractUploadResponse
from app.routes import contracts as contracts_routes
from tests.fakes import FakeCollection


INTERNAL_DOCUMENT = {
    "_id": ObjectId(),
    "filename": "agreement.pdf",
    "stored_filename": "internal-name.pdf",
    "file_path": "/tmp/private/agreement.pdf",
    "size_bytes": 2048,
    "sha256": "a" * 64,
    "text_content": "FULL PRIVATE CONTRACT TEXT",
    "status": "uploaded",
    "created_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
    "analysis_run_id": "run-secret",
    "analysis_started_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
    "analysis_lease_expires_at": datetime(2026, 1, 3, tzinfo=timezone.utc),
}


class ContractResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_contract_exposes_only_public_fields(self):
        collection = FakeCollection([INTERNAL_DOCUMENT])

        with patch.object(database, "contracts_collection", collection):
            result = await contracts_routes.get_contract(str(INTERNAL_DOCUMENT["_id"]))

        self.assertIsInstance(result, ContractPublic)
        payload = result.model_dump(by_alias=True)
        self.assertEqual(
            set(payload),
            {
                "id",
                "_id",
                "filename",
                "size_bytes",
                "sha256",
                "created_at",
                "status",
            },
        )
        self.assertEqual(payload["_id"], payload["id"])
        serialized = str(payload)
        for private_value in (
            "FULL PRIVATE CONTRACT TEXT",
            "/tmp/private/agreement.pdf",
            "internal-name.pdf",
            "run-secret",
        ):
            self.assertNotIn(private_value, serialized)

    async def test_list_contracts_is_public_and_sorted_newest_first(self):
        now = datetime(2026, 5, 1, tzinfo=timezone.utc)
        newest = {
            "_id": ObjectId(),
            "filename": "newest.pdf",
            "file_path": "/tmp/newest.pdf",
            "text_content": "newest private text",
            "created_at": now,
            "status": "processed",
        }
        older = {
            "_id": ObjectId(),
            "filename": "older.pdf",
            "file_path": "/tmp/older.pdf",
            "text_content": "older private text",
            "created_at": now - timedelta(days=2),
            "status": "uploaded",
        }
        legacy = {
            "_id": ObjectId(),
            "filename": "legacy.pdf",
            "file_path": "/tmp/legacy.pdf",
            "text_content": "legacy private text",
            "status": "uploaded",
        }
        collection = FakeCollection([legacy, older, newest])

        with patch.object(database, "contracts_collection", collection):
            result = await contracts_routes.list_contracts()

        self.assertIsInstance(result, ContractListResponse)
        filenames = [contract.filename for contract in result.contracts]
        self.assertEqual(filenames, ["newest.pdf", "older.pdf", "legacy.pdf"])
        serialized = str(result.model_dump())
        self.assertNotIn("private text", serialized)
        self.assertNotIn("/tmp/", serialized)


class ContractUploadTests(unittest.IsolatedAsyncioTestCase):
    async def test_upload_persists_created_at_and_hash_without_returning_text(self):
        body = b"A valid contract body."
        upload = UploadFile(
            file=io.BytesIO(body),
            filename="uploaded.txt",
            headers=None,
        )
        collection = FakeCollection()

        with tempfile.TemporaryDirectory() as temp_directory:
            with (
                patch.object(contracts_routes, "UPLOAD_DIR", Path(temp_directory)),
                patch.object(
                    contracts_routes,
                    "extract_text",
                    return_value="Extracted contract text",
                ),
                patch.object(database, "contracts_collection", collection),
            ):
                result = await contracts_routes.upload_contract(upload)

        self.assertIsInstance(result, ContractUploadResponse)
        payload = result.model_dump()
        self.assertEqual(
            set(payload),
            {
                "message",
                "contract_id",
                "filename",
                "size_bytes",
                "sha256",
                "created_at",
                "status",
                "duplicate",
            },
        )
        self.assertFalse(payload["duplicate"])
        self.assertNotIn("Extracted contract text", str(payload))
        self.assertEqual(result.sha256, hashlib.sha256(body).hexdigest())

        self.assertEqual(len(collection.documents), 1)
        stored = collection.documents[0]
        self.assertEqual(stored["sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(stored["size_bytes"], len(body))
        self.assertIsInstance(stored["created_at"], datetime)
        self.assertIsNotNone(stored["created_at"].tzinfo)
        self.assertEqual(stored["status"], "uploaded")
        self.assertEqual(stored["text_content"], "Extracted contract text")
        self.assertEqual(stored["filename"], "uploaded.txt")


if __name__ == "__main__":
    unittest.main()
