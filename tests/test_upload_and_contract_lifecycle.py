import asyncio
import hashlib
from datetime import datetime, timedelta, timezone

from app.config import MAX_FILE_SIZE_BYTES, UPLOAD_BODY_OVERHEAD_BYTES
from app.service import contracts_service
from app.service.document_parser import DocumentParseError
from tests.conftest import API_KEY_A, API_KEY_B, add_contract

TEXT = b"This Services Agreement is made between Acme Ltd and Beta LLC. " * 3


def txt(name="agreement.txt", body=TEXT):
    return {"file": (name, body, "text/plain")}


class TestUploadValidation:
    async def test_valid_text_upload_stores_the_contract(self, client, db):
        response = await client.post("/contracts/upload", files=txt())
        assert response.status_code == 200
        body = response.json()
        assert body["duplicate"] is False
        assert body["sha256"] == hashlib.sha256(TEXT).hexdigest()
        stored = db.contracts.documents[0]
        assert stored["text_content"].startswith("This Services Agreement")
        assert "file_path" not in stored and "stored_filename" not in stored

    async def test_disallowed_extension_is_rejected(self, client):
        response = await client.post("/contracts/upload", files=txt("evil.exe"))
        assert response.status_code == 400

    async def test_empty_file_is_rejected(self, client):
        response = await client.post("/contracts/upload", files=txt(body=b""))
        assert response.status_code == 400

    async def test_fake_pdf_is_rejected_by_content_sniffing(self, client, db):
        response = await client.post("/contracts/upload", files=txt("contract.pdf"))
        assert response.status_code == 415
        assert "PDF" in response.json()["detail"]
        assert db.contracts.documents == []

    async def test_binary_data_named_txt_is_rejected(self, client):
        response = await client.post("/contracts/upload", files=txt(body=b"abc\x00\x01\x02def"))
        assert response.status_code == 415

    async def test_parser_errors_are_reported_to_the_client(self, client, monkeypatch):
        def fail(*args, **kwargs):
            raise DocumentParseError("The PDF has 900 pages; the limit is 500.")

        monkeypatch.setattr(contracts_service, "extract_text", fail)
        response = await client.post("/contracts/upload", files=txt())
        assert response.status_code == 422
        assert "900 pages" in response.json()["detail"]

    async def test_unexpected_parser_failures_stay_generic(self, client, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("secret internal path /srv/x")

        monkeypatch.setattr(contracts_service, "extract_text", boom)
        response = await client.post("/contracts/upload", files=txt())
        assert response.status_code == 422
        assert "secret" not in response.text

    async def test_text_longer_than_the_analysis_limit_is_rejected_up_front(self, client, configure):
        configure(MAX_CONTRACT_CHARS=100)
        response = await client.post("/contracts/upload", files=txt(body=b"word " * 200))
        assert response.status_code == 422
        assert "limit" in response.json()["detail"]


class TestUploadSizeLimits:
    async def test_declared_size_over_the_limit_is_rejected_before_reading(self, client):
        body = b"x" * (MAX_FILE_SIZE_BYTES + UPLOAD_BODY_OVERHEAD_BYTES + 1)
        response = await client.post("/contracts/upload", files=txt(body=body))
        assert response.status_code == 413
        assert "Request body exceeds" in response.json()["detail"]

    async def test_file_just_over_the_limit_is_rejected_by_the_route(self, client, upload_dir):
        body = b"x" * (MAX_FILE_SIZE_BYTES + 1)
        response = await client.post("/contracts/upload", files=txt(body=body))
        assert response.status_code == 413
        assert "10 MB" in response.json()["detail"]
        assert list(upload_dir.iterdir()) == []

    async def test_chunked_upload_without_content_length_is_cut_off(self, client):
        async def body():
            yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
            for _ in range(MAX_FILE_SIZE_BYTES // (1024 * 1024) + 2):
                yield b"a" * (1024 * 1024)
            yield b"\r\n--x--\r\n"

        response = await client.post(
            "/contracts/upload",
            content=body(),
            headers={"content-type": "multipart/form-data; boundary=x"},
        )
        assert response.status_code == 413

    async def test_oversized_json_bodies_are_rejected(self, client):
        response = await client.post(
            f"/analysis/{'0' * 24}/jobs",
            content=b"{" + b" " * (2 * 1024 * 1024) + b"}",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 413


class TestDeduplicationAndRetention:
    async def test_identical_upload_returns_the_existing_contract(self, client, db):
        first = (await client.post("/contracts/upload", files=txt())).json()
        second = (await client.post("/contracts/upload", files=txt("renamed.txt"))).json()
        assert second["duplicate"] is True
        assert second["contract_id"] == first["contract_id"]
        assert len(db.contracts.documents) == 1

    async def test_concurrent_identical_uploads_deduplicate_via_unique_index(
        self, client, db, monkeypatch
    ):
        original_extract = contracts_service.extract_text
        arrived = 0
        barrier = asyncio.Event()

        def slow_extract(*args, **kwargs):
            return original_extract(*args, **kwargs)

        async def synced_threadpool(func, *args, **kwargs):
            nonlocal arrived
            if func is slow_extract:
                arrived += 1
                if arrived == 2:
                    barrier.set()
                await barrier.wait()
            return func(*args, **kwargs)

        monkeypatch.setattr(contracts_service, "extract_text", slow_extract)
        monkeypatch.setattr(contracts_service, "run_in_threadpool", synced_threadpool)

        first_resp, second_resp = await asyncio.gather(
            client.post("/contracts/upload", files=txt("a.txt")),
            client.post("/contracts/upload", files=txt("b.txt")),
        )
        assert first_resp.status_code == 200
        assert second_resp.status_code == 200
        first, second = first_resp.json(), second_resp.json()
        assert first["contract_id"] == second["contract_id"]
        assert sorted([first["duplicate"], second["duplicate"]]) == [False, True]
        assert len(db.contracts.documents) == 1

    async def test_each_owner_gets_their_own_copy(self, client, configure, db):
        configure(AUTH_ENABLED=True, API_KEYS=f"{API_KEY_A},{API_KEY_B}")
        a = (await client.post("/contracts/upload", files=txt(), headers={"X-API-Key": API_KEY_A})).json()
        b = (await client.post("/contracts/upload", files=txt(), headers={"X-API-Key": API_KEY_B})).json()
        again = (await client.post("/contracts/upload", files=txt(), headers={"X-API-Key": API_KEY_A})).json()
        assert a["contract_id"] != b["contract_id"]
        assert again["contract_id"] == a["contract_id"]
        assert {doc["owner_id"] for doc in db.contracts.documents} != {None}

    async def test_original_file_is_deleted_by_default(self, client, upload_dir):
        await client.post("/contracts/upload", files=txt())
        assert list(upload_dir.iterdir()) == []

    async def test_original_file_can_be_retained_and_is_removed_on_delete(
        self, client, configure, upload_dir, db
    ):
        configure(STORE_ORIGINAL_FILES=True)
        body = (await client.post("/contracts/upload", files=txt())).json()
        assert len(list(upload_dir.iterdir())) == 1
        assert "file_path" in db.contracts.documents[0]
        assert "file_path" not in (await client.get(f"/contracts/{body['contract_id']}")).text

        assert (await client.delete(f"/contracts/{body['contract_id']}")).status_code == 204
        assert list(upload_dir.iterdir()) == []

    async def test_failed_uploads_leave_no_file_behind(self, client, upload_dir):
        await client.post("/contracts/upload", files=txt("contract.pdf"))
        assert list(upload_dir.iterdir()) == []


class TestPagination:
    async def test_pages_are_newest_first_with_totals(self, client, db):
        now = datetime.now(timezone.utc)
        ids = [
            add_contract(db, created_at=now - timedelta(minutes=index), sha256=str(index) * 64)
            for index in range(5)
        ]

        page1 = (await client.get("/contracts/?limit=2&offset=0")).json()
        page2 = (await client.get("/contracts/?limit=2&offset=2")).json()
        page3 = (await client.get("/contracts/?limit=2&offset=4")).json()

        assert [c["id"] for c in page1["contracts"]] == ids[0:2]
        assert [c["id"] for c in page2["contracts"]] == ids[2:4]
        assert [c["id"] for c in page3["contracts"]] == ids[4:5]
        assert page1["total"] == 5 and page1["limit"] == 2 and page2["offset"] == 2

    async def test_invalid_paging_parameters_are_rejected(self, client):
        assert (await client.get("/contracts/?limit=0")).status_code == 422
        assert (await client.get("/contracts/?limit=101")).status_code == 422
        assert (await client.get("/contracts/?offset=-1")).status_code == 422


class TestDelete:
    async def test_delete_removes_contract_and_analysis(self, client, db):
        contract_id = add_contract(db)
        db.analysis.documents.append({"contract_id": contract_id, "status": "complete"})

        assert (await client.delete(f"/contracts/{contract_id}")).status_code == 204
        assert db.contracts.documents == []
        assert db.analysis.documents == []
        assert (await client.delete(f"/contracts/{contract_id}")).status_code == 404

    async def test_delete_is_refused_while_an_analysis_is_running(self, client, db):
        contract_id = add_contract(db)
        db.analysis.documents.append(
            {
                "contract_id": contract_id,
                "analysis_run_id": "run-1",
                "analysis_fence": 1,
                "analysis_lease_expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }
        )
        response = await client.delete(f"/contracts/{contract_id}")
        assert response.status_code == 409
        assert len(db.contracts.documents) == 1

    async def test_invalid_id_is_a_400(self, client):
        assert (await client.delete("/contracts/not-an-id")).status_code == 400
