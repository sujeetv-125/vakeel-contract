"""Domain service for contract upload, retrieval, listing, and deletion."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
from typing import Any, BinaryIO
import uuid

from bson import ObjectId
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.concurrency import run_in_threadpool

from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_MB,
    UPLOAD_DIR,
    get_settings,
)
from app.models import (
    ContractContentPublic,
    ContractListResponse,
    ContractPublic,
    ContractUploadResponse,
    PageOffsetPublic,
)
from app.repository import analysis as analysis_repo
from app.repository import analysis_runs as analysis_runs_repo
from app.repository import contracts as contracts_repo
from app.service.document_parser import (
    DocumentParseError,
    detect_content_mismatch,
    extract_document,
    extract_text,
)
from app.service.errors import (
    ContractNotFoundError,
    InvalidContractIdError,
    UploadContentMismatchError,
    UploadDuplicateConflictError,
    UploadStorageError,
    UploadTooLargeError,
    UploadUnprocessableError,
    UploadValidationError,
)


logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MB
_DEFAULT_EXTRACT_TEXT = extract_text


def parse_contract_id(contract_id: str) -> ObjectId:
    if not ObjectId.is_valid(contract_id):
        raise InvalidContractIdError("Invalid contract ID.")
    return ObjectId(contract_id)


def save_file(
    source: BinaryIO,
    destination: Path,
    max_size: int,
) -> tuple[int, str]:
    """Save an uploaded file in chunks and return ``(size, sha256)``."""

    total_size = 0
    digest = hashlib.sha256()

    try:
        with destination.open("xb") as output:
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break

                total_size += len(chunk)
                if total_size > max_size:
                    raise UploadTooLargeError(f"File exceeds {MAX_FILE_SIZE_MB} MB.")

                digest.update(chunk)
                output.write(chunk)

        return total_size, digest.hexdigest()

    except Exception:
        destination.unlink(missing_ok=True)
        raise


def to_public_contract(document: dict[str, Any]) -> ContractPublic:
    """Map an internal MongoDB document to the public allowlist."""

    return ContractPublic(
        id=str(document["_id"]),
        filename=document.get("filename") or "",
        size_bytes=document.get("size_bytes"),
        sha256=document.get("sha256"),
        created_at=document.get("created_at"),
        status=document.get("status") or "uploaded",
    )


def _duplicate_upload_response(
    existing: dict[str, Any],
    *,
    original_filename: str,
    file_size: int,
    sha256: str,
) -> ContractUploadResponse:
    return ContractUploadResponse(
        message="This file was already uploaded; returning the existing contract.",
        contract_id=str(existing["_id"]),
        filename=existing.get("filename") or original_filename,
        size_bytes=existing.get("size_bytes") or file_size,
        sha256=sha256,
        created_at=existing.get("created_at") or datetime.now(timezone.utc),
        status=existing.get("status") or "uploaded",
        duplicate=True,
    )


def _clean_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        raise UploadValidationError("Filename is missing.")
    return Path(raw_filename.replace("\\", "/")).name


def _validated_extension(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in {ext.lower() for ext in ALLOWED_EXTENSIONS}:
        raise UploadValidationError("Only PDF, DOCX, and TXT files are allowed.")
    return extension


def _remove_retained_file(stored_path: str | None) -> None:
    """Delete a retained upload, but only if it lives inside the upload directory."""

    if not stored_path:
        return
    try:
        candidate = Path(stored_path).resolve()
        if Path(UPLOAD_DIR).resolve() in candidate.parents:
            candidate.unlink(missing_ok=True)
    except OSError:
        logger.exception("Could not remove the retained file for a deleted contract")


async def upload_contract(
    *,
    filename: str | None,
    file_obj: BinaryIO,
    owner_id: str | None = None,
) -> ContractUploadResponse:
    """Validate, stream, deduplicate, extract text/page offsets, and persist a contract."""

    settings = get_settings()
    file_path: Path | None = None
    keep_file = False

    try:
        original_filename = _clean_filename(filename)
        extension = _validated_extension(original_filename)

        upload_dir = Path(UPLOAD_DIR)
        await run_in_threadpool(upload_dir.mkdir, parents=True, exist_ok=True)
        unique_name = f"{uuid.uuid4().hex}{extension}"
        file_path = upload_dir / unique_name

        max_size = MAX_FILE_SIZE_MB * 1024 * 1024
        try:
            file_size, sha256 = await run_in_threadpool(
                save_file,
                file_obj,
                file_path,
                max_size,
            )
        except UploadTooLargeError:
            raise
        except OSError as exc:
            logger.exception("File saving failed")
            raise UploadStorageError("Could not save file.") from exc

        if file_size == 0:
            raise UploadValidationError("Uploaded file is empty.")

        try:
            mismatch = await run_in_threadpool(
                detect_content_mismatch, file_path, extension
            )
        except OSError as exc:
            logger.exception("File inspection failed")
            raise UploadStorageError("A file operation failed.") from exc
        if mismatch:
            raise UploadContentMismatchError(mismatch)

        try:
            existing = await contracts_repo.find_by_hash(sha256, owner_id)
        except PyMongoError as exc:
            logger.exception("MongoDB duplicate lookup failed")
            raise UploadStorageError("Could not save contract information.") from exc
        if existing is not None:
            return _duplicate_upload_response(
                existing,
                original_filename=original_filename,
                file_size=file_size,
                sha256=sha256,
            )

        page_offsets: list[dict[str, int]] = []
        try:
            if extract_text is _DEFAULT_EXTRACT_TEXT:
                parsed_doc = await run_in_threadpool(
                    extract_document,
                    str(file_path),
                    max_pages=settings.max_pdf_pages,
                )
                parsed = parsed_doc.text
                page_offsets = parsed_doc.page_offsets
            else:
                parsed = await run_in_threadpool(
                    extract_text,
                    str(file_path),
                    max_pages=settings.max_pdf_pages,
                )
            if not isinstance(parsed, str) or not parsed.strip():
                raise DocumentParseError("No text could be extracted.")
        except DocumentParseError as exc:
            logger.warning("Document rejected: %s", exc)
            raise UploadUnprocessableError(str(exc)) from exc
        except Exception as exc:
            logger.exception("Document text extraction failed")
            raise UploadUnprocessableError(
                "Could not extract text from the document."
            ) from exc

        if len(parsed) > settings.max_contract_chars:
            raise UploadUnprocessableError(
                f"The extracted text is {len(parsed):,} characters; the limit is "
                f"{settings.max_contract_chars:,}."
            )

        created_at = datetime.now(timezone.utc)
        contract_data: dict[str, Any] = {
            "filename": original_filename,
            "size_bytes": file_size,
            "sha256": sha256,
            "text_content": parsed,
            "status": "uploaded",
            "created_at": created_at,
        }
        if page_offsets:
            contract_data["page_offsets"] = page_offsets
        if owner_id:
            contract_data["owner_id"] = owner_id
        if settings.store_original_files:
            contract_data["stored_filename"] = unique_name
            contract_data["file_path"] = str(file_path)

        try:
            inserted_id = await contracts_repo.insert_contract(contract_data)
        except DuplicateKeyError as exc:
            try:
                existing = await contracts_repo.find_by_hash(sha256, owner_id)
            except PyMongoError as lookup_exc:
                logger.exception("MongoDB lookup after duplicate upload failed")
                raise UploadStorageError("Could not save contract information.") from lookup_exc
            if existing is not None:
                return _duplicate_upload_response(
                    existing,
                    original_filename=original_filename,
                    file_size=file_size,
                    sha256=sha256,
                )
            raise UploadDuplicateConflictError(
                "A duplicate upload was detected; please retry."
            ) from exc
        except PyMongoError as exc:
            logger.exception("MongoDB contract insertion failed")
            raise UploadStorageError("Could not save contract information.") from exc

        keep_file = settings.store_original_files

        return ContractUploadResponse(
            message="Contract uploaded successfully",
            contract_id=str(inserted_id),
            filename=original_filename,
            size_bytes=file_size,
            sha256=sha256,
            created_at=created_at,
            status="uploaded",
        )

    except OSError as exc:
        logger.exception("File operation failed")
        raise UploadStorageError("A file operation failed.") from exc

    finally:
        if file_path is not None and not keep_file:
            file_path.unlink(missing_ok=True)
        file_obj.close()


async def list_contracts(
    *,
    owner_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> ContractListResponse:
    try:
        documents, total = await contracts_repo.list_contracts(
            owner_id=owner_id,
            limit=limit,
            offset=offset,
        )
    except PyMongoError as exc:
        logger.exception("Failed to retrieve contracts")
        raise UploadStorageError("Could not retrieve contracts.") from exc

    return ContractListResponse(
        contracts=[to_public_contract(doc) for doc in documents],
        total=total,
        limit=limit,
        offset=offset,
    )


async def get_contract(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> ContractPublic:
    oid = parse_contract_id(contract_id)
    try:
        document = await contracts_repo.find_public_by_id(oid, owner_id)
    except PyMongoError as exc:
        logger.exception("Failed to retrieve contract")
        raise UploadStorageError("Could not retrieve contract.") from exc

    if document is None:
        raise ContractNotFoundError("Contract not found.")
    return to_public_contract(document)


async def get_contract_content(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> ContractContentPublic:
    """Return extracted text and PDF page offsets for client-side evidence highlighting."""

    oid = parse_contract_id(contract_id)
    try:
        document = await contracts_repo.find_content_by_id(oid, owner_id)
    except PyMongoError as exc:
        logger.exception("Failed to retrieve contract content")
        raise UploadStorageError("Could not retrieve contract content.") from exc

    if document is None:
        raise ContractNotFoundError("Contract not found.")

    text = str(document.get("text_content") or "")
    raw_offsets = document.get("page_offsets")
    offsets: list[PageOffsetPublic] = []
    if isinstance(raw_offsets, list):
        for span in raw_offsets:
            if not isinstance(span, dict):
                continue
            page = span.get("page")
            start = span.get("start")
            end = span.get("end")
            if isinstance(page, int) and isinstance(start, int) and isinstance(end, int):
                if page >= 1 and start >= 0 and end >= start:
                    offsets.append(PageOffsetPublic(page=page, start=start, end=end))

    return ContractContentPublic(
        contract_id=str(oid),
        filename=str(document.get("filename") or ""),
        char_count=len(text),
        text_content=text,
        page_offsets=offsets,
    )


async def delete_contract(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> None:
    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)
    delete_lock: analysis_repo.DeleteLock | None = None
    contract_deleted = False

    try:
        contract = await contracts_repo.find_for_delete(oid, owner_id)
        if contract is None:
            raise ContractNotFoundError("Contract not found.")

        delete_lock = await analysis_repo.claim_delete_lock(canonical_id)
        await contracts_repo.delete_by_id(oid)
        contract_deleted = True
        await analysis_repo.delete_with_lock(delete_lock)
        await analysis_runs_repo.delete_by_contract_id(canonical_id)
    except PyMongoError as exc:
        if delete_lock is not None and not contract_deleted:
            await analysis_repo.release_delete_lock(delete_lock)
        logger.exception("Failed to delete contract")
        raise UploadStorageError("Could not delete contract.") from exc

    _remove_retained_file(contract.get("file_path"))
