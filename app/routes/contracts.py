from datetime import datetime, timezone
import hashlib
import logging
import uuid
from pathlib import Path
from typing import Annotated, BinaryIO

from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool

from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_MB,
    UPLOAD_DIR,
    get_settings,
)
from app.database import (
    find_active_analysis_lock,
    get_analysis_collection,
    get_contracts_collection,
)
from app.models import (
    ContractListResponse,
    ContractPublic,
    ContractUploadResponse,
)
from app.ratelimit import limit_requests
from app.security import OwnerId, authenticated_owner, owner_filter
from app.service.document_parser import (
    DocumentParseError,
    detect_content_mismatch,
    extract_text,
)


router = APIRouter(
    prefix="/contracts",
    tags=["contracts"],
    dependencies=[Depends(authenticated_owner), Depends(limit_requests)],
)

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MB

_INTERNAL_CONTRACT_FIELDS = {
    "text_content": 0,
    "file_path": 0,
    "stored_filename": 0,
    "owner_id": 0,
    "analysis_run_id": 0,
    "analysis_fence": 0,
    "analysis_started_at": 0,
    "analysis_lease_expires_at": 0,
}


class FileTooLargeError(Exception):
    """Raised when the uploaded file exceeds the size limit."""


def save_file(
    source: BinaryIO,
    destination: Path,
    max_size: int
) -> tuple[int, str]:
    """Save an uploaded file in chunks and return (size, sha256)."""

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
                    raise FileTooLargeError

                digest.update(chunk)
                output.write(chunk)

        return total_size, digest.hexdigest()

    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _public_contract(document: dict) -> ContractPublic:
    """Map an internal MongoDB document to the public allowlist."""

    contract_id = str(document["_id"])
    return ContractPublic(
        id=contract_id,
        mongo_id=contract_id,
        filename=document.get("filename") or "",
        size_bytes=document.get("size_bytes"),
        sha256=document.get("sha256"),
        created_at=document.get("created_at"),
        status=document.get("status") or "uploaded",
    )


def _clean_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        raise HTTPException(status_code=400, detail="Filename is missing.")
    return Path(raw_filename.replace("\\", "/")).name


def _validated_extension(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in {ext.lower() for ext in ALLOWED_EXTENSIONS}:
        raise HTTPException(
            status_code=400,
            detail="Only PDF and TXT files are allowed.",
        )
    return extension


def _object_id(contract_id: str) -> ObjectId:
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(status_code=400, detail="Invalid contract ID.")
    return ObjectId(contract_id)


@router.post(
    "/upload",
    response_model=ContractUploadResponse,
)
async def upload_contract(
    file: UploadFile = File(...),
    owner_id: OwnerId = None,
):
    """Upload a contract, extract text and save metadata in MongoDB.

    Uploading a file that this owner already uploaded returns the existing
    contract (``duplicate: true``) instead of storing it again.
    """

    settings = get_settings()
    file_path: Path | None = None
    keep_file = False

    try:
        # 1. Validate filename and extension
        original_filename = _clean_filename(file.filename)
        extension = _validated_extension(original_filename)

        # 2. Create upload directory and a unique, non-guessable stored name
        upload_dir = Path(UPLOAD_DIR)
        await run_in_threadpool(upload_dir.mkdir, parents=True, exist_ok=True)
        unique_name = f"{uuid.uuid4().hex}{extension}"
        file_path = upload_dir / unique_name

        # 3. Save uploaded file (streamed, size-capped, hashed)
        max_size = MAX_FILE_SIZE_MB * 1024 * 1024
        try:
            file_size, sha256 = await run_in_threadpool(
                save_file,
                file.file,
                file_path,
                max_size,
            )
        except FileTooLargeError as exc:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {MAX_FILE_SIZE_MB} MB.",
            ) from exc
        except OSError as exc:
            logger.exception("File saving failed")
            raise HTTPException(status_code=500, detail="Could not save file.") from exc

        # 4. Reject empty files
        if file_size == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        # 5. Check the content matches the extension (extensions are easy to fake)
        try:
            mismatch = await run_in_threadpool(
                detect_content_mismatch, file_path, extension
            )
        except OSError as exc:
            logger.exception("File inspection failed")
            raise HTTPException(status_code=500, detail="A file operation failed.") from exc
        if mismatch:
            raise HTTPException(status_code=415, detail=mismatch)

        # 6. De-duplicate by content hash (scoped to the owner)
        try:
            existing = await get_contracts_collection().find_one(
                {"sha256": sha256, **owner_filter(owner_id)},
                _INTERNAL_CONTRACT_FIELDS,
            )
        except PyMongoError as exc:
            logger.exception("MongoDB duplicate lookup failed")
            raise HTTPException(
                status_code=500,
                detail="Could not save contract information.",
            ) from exc
        if existing is not None:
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

        # 7. Extract document text
        try:
            parsed = await run_in_threadpool(
                extract_text,
                str(file_path),
                max_pages=settings.max_pdf_pages,
            )
            if not isinstance(parsed, str) or not parsed.strip():
                raise DocumentParseError("No text could be extracted.")
        except DocumentParseError as exc:
            logger.warning("Document rejected: %s", exc)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Document text extraction failed")
            raise HTTPException(
                status_code=422,
                detail="Could not extract text from the document.",
            ) from exc

        # 8. Keep the text within what the analysis step can accept
        if len(parsed) > settings.gemini_max_input_chars:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"The extracted text is {len(parsed):,} characters; the limit is "
                    f"{settings.gemini_max_input_chars:,}."
                ),
            )

        # 9. Save contract information in MongoDB
        created_at = datetime.now(timezone.utc)
        contract_data = {
            "filename": original_filename,
            "size_bytes": file_size,
            "sha256": sha256,
            "text_content": parsed,
            "status": "uploaded",
            "created_at": created_at,
        }
        if owner_id:
            contract_data["owner_id"] = owner_id
        if settings.store_original_files:
            contract_data["stored_filename"] = unique_name
            contract_data["file_path"] = str(file_path)

        try:
            result = await get_contracts_collection().insert_one(contract_data)
        except PyMongoError as exc:
            logger.exception("MongoDB contract insertion failed")
            raise HTTPException(
                status_code=500,
                detail="Could not save contract information.",
            ) from exc

        keep_file = settings.store_original_files

        # 10. Return only public fields (never the extracted text or stored path)
        return ContractUploadResponse(
            message="Contract uploaded successfully",
            contract_id=str(result.inserted_id),
            filename=original_filename,
            size_bytes=file_size,
            sha256=sha256,
            created_at=created_at,
            status="uploaded",
        )

    except OSError as exc:
        logger.exception("File operation failed")
        raise HTTPException(status_code=500, detail="A file operation failed.") from exc

    finally:
        # The raw file is only needed for extraction unless explicitly retained.
        if file_path is not None and not keep_file:
            file_path.unlink(missing_ok=True)
        file.file.close()


@router.get("/", response_model=ContractListResponse)
async def list_contracts(
    owner_id: OwnerId = None,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size")] = 20,
    offset: Annotated[int, Query(ge=0, description="Contracts to skip")] = 0,
):
    """List uploaded contracts, newest first, one page at a time."""

    query = owner_filter(owner_id)

    try:
        collection = get_contracts_collection()
        total = await collection.count_documents(query)
        cursor = (
            collection.find(query, _INTERNAL_CONTRACT_FIELDS)
            .sort([("created_at", -1), ("_id", -1)])
            .skip(offset)
            .limit(limit)
        )

        contracts = [_public_contract(doc) async for doc in cursor]

        return ContractListResponse(
            contracts=contracts,
            total=total,
            limit=limit,
            offset=offset,
        )

    except PyMongoError as exc:
        logger.exception("Failed to retrieve contracts")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contracts."
        ) from exc


@router.get("/{contract_id}", response_model=ContractPublic)
async def get_contract(contract_id: str, owner_id: OwnerId = None):
    """Get a specific contract by ID, returning public fields only."""

    oid = _object_id(contract_id)

    try:
        contract = await get_contracts_collection().find_one(
            {"_id": oid, **owner_filter(owner_id)},
            _INTERNAL_CONTRACT_FIELDS,
        )
    except PyMongoError as exc:
        logger.exception("Failed to retrieve contract")
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contract."
        ) from exc

    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")

    return _public_contract(contract)


@router.delete("/{contract_id}", status_code=204, response_class=Response)
async def delete_contract(contract_id: str, owner_id: OwnerId = None):
    """Delete a contract, its saved analysis and any retained original file."""

    oid = _object_id(contract_id)
    canonical_id = str(oid)

    try:
        contracts = get_contracts_collection()
        contract = await contracts.find_one(
            {"_id": oid, **owner_filter(owner_id)},
            {"_id": 1, "file_path": 1},
        )
        if contract is None:
            raise HTTPException(status_code=404, detail="Contract not found.")

        analysis = get_analysis_collection()
        if await find_active_analysis_lock(analysis, canonical_id) is not None:
            raise HTTPException(
                status_code=409,
                detail="This contract is being analyzed; try again when it finishes.",
            )

        await analysis.delete_one({"contract_id": canonical_id})
        await contracts.delete_one({"_id": oid})
    except PyMongoError as exc:
        logger.exception("Failed to delete contract")
        raise HTTPException(status_code=500, detail="Could not delete contract.") from exc

    _remove_retained_file(contract.get("file_path"))
    return Response(status_code=204)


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
