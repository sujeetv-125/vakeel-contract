from datetime import datetime, timezone
import hashlib
import logging
import uuid
from pathlib import Path
from typing import BinaryIO

from bson import ObjectId
from fastapi import APIRouter, File, HTTPException, UploadFile
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool

from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_MB,
    UPLOAD_DIR,
)
from app.database import get_contracts_collection
from app.models import (
    ContractListResponse,
    ContractPublic,
    ContractUploadResponse,
)
from app.service.document_parser import extract_text


router = APIRouter(
    prefix="/contracts",
    tags=["contracts"]
)

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MB

_INTERNAL_CONTRACT_FIELDS = {
    "text_content": 0,
    "file_path": 0,
    "stored_filename": 0,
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


@router.post(
    "/upload",
    response_model=ContractUploadResponse,
)
async def upload_contract(file: UploadFile = File(...)):
    """Upload a contract, extract text and save metadata in MongoDB."""

    file_path = None

    try:
        # 1. Validate filename
        if not file.filename:
            raise HTTPException(
                status_code=400,
                detail="Filename is missing."
            )

        original_filename = Path(
            file.filename.replace("\\", "/")
        ).name

        # 2. Validate extension
        extension = Path(original_filename).suffix.lower()

        allowed_extensions = {
            ext.lower() for ext in ALLOWED_EXTENSIONS
        }

        if extension not in allowed_extensions:
            raise HTTPException(
                status_code=400,
                detail="Only PDF and TXT files are allowed."
            )

        # 3. Create upload directory
        upload_dir = Path(UPLOAD_DIR)
        upload_dir.mkdir(parents=True, exist_ok=True)

        # 4. Generate unique filename
        unique_name = f"{uuid.uuid4().hex}{extension}"
        file_path = upload_dir / unique_name

        # 5. Save uploaded file
        max_size = MAX_FILE_SIZE_MB * 1024 * 1024

        try:
            file_size, sha256 = await run_in_threadpool(
                save_file,
                file.file,
                file_path,
                max_size,
            )

        except FileTooLargeError:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {MAX_FILE_SIZE_MB} MB."
            )

        except OSError:
            logger.exception("File saving failed")
            raise HTTPException(
                status_code=500,
                detail="Could not save file."
            )

        # 6. Reject empty files
        if file_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty."
            )

        # 7. Extract document text
        try:
            parsed = await run_in_threadpool(extract_text, str(file_path))

            if not isinstance(parsed, str) or not parsed.strip():
                raise ValueError("No text could be extracted.")

        except Exception:
            logger.exception("Document text extraction failed")
            raise HTTPException(
                status_code=422,
                detail="Could not extract text from the document."
            )

        # 8. Save contract information in MongoDB
        created_at = datetime.now(timezone.utc)
        contract_data = {
            "filename": original_filename,
            "stored_filename": unique_name,
            "file_path": str(file_path),
            "size_bytes": file_size,
            "sha256": sha256,
            "text_content": parsed,
            "status": "uploaded",
            "created_at": created_at,
        }

        try:
            result = await get_contracts_collection().insert_one(contract_data)

        except PyMongoError:
            logger.exception("MongoDB contract insertion failed")
            raise HTTPException(
                status_code=500,
                detail="Could not save contract information."
            )

        # 9. Return only public fields (never the extracted text or stored path)
        return ContractUploadResponse(
            message="Contract uploaded successfully",
            contract_id=str(result.inserted_id),
            filename=original_filename,
            size_bytes=file_size,
            sha256=sha256,
            created_at=created_at,
            status="uploaded",
        )

    except HTTPException:
        if file_path is not None:
            file_path.unlink(missing_ok=True)
        raise

    except OSError:
        logger.exception("File operation failed")

        if file_path is not None:
            file_path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=500,
            detail="A file operation failed."
        )

    finally:
        file.file.close()


@router.get("/", response_model=ContractListResponse)
async def list_contracts():
    """List all uploaded contracts, newest first."""

    try:
        contracts = []
        cursor = get_contracts_collection().find(
            {},
            _INTERNAL_CONTRACT_FIELDS,
        ).sort("created_at", -1)

        async for doc in cursor:
            contracts.append(_public_contract(doc))

        return ContractListResponse(contracts=contracts)

    except PyMongoError:
        logger.exception("Failed to retrieve contracts")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contracts."
        )


@router.get("/{contract_id}", response_model=ContractPublic)
async def get_contract(contract_id: str):
    """Get a specific contract by ID, returning public fields only."""

    # Validate MongoDB ObjectId
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid contract ID."
        )

    try:
        contract = await get_contracts_collection().find_one(
            {"_id": ObjectId(contract_id)},
            _INTERNAL_CONTRACT_FIELDS,
        )

        if contract is None:
            raise HTTPException(
                status_code=404,
                detail="Contract not found."
            )

        return _public_contract(contract)

    except PyMongoError:
        logger.exception("Failed to retrieve contract")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contract."
        )
