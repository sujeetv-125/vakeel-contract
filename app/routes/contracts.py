from bson import ObjectId
import logging
import uuid
from pathlib import Path
from typing import BinaryIO

from fastapi import APIRouter, UploadFile, File, HTTPException
from pymongo.errors import PyMongoError

from app.database import contracts_collection
from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_MB,
    UPLOAD_DIR,
)
from app.service.document_parser import extract_text


router = APIRouter(
    prefix="/contracts",
    tags=["contracts"]
)

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 MB


class FileTooLargeError(Exception):
    """Raised when the uploaded file exceeds the size limit."""


def save_file(
    source: BinaryIO,
    destination: Path,
    max_size: int
) -> int:
    """Save uploaded file in chunks."""

    total_size = 0

    try:
        with destination.open("xb") as output:

            while True:
                chunk = source.read(CHUNK_SIZE)

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > max_size:
                    raise FileTooLargeError

                output.write(chunk)

        return total_size

    except Exception:
        destination.unlink(missing_ok=True)
        raise


@router.post("/upload")
def upload_contract(file: UploadFile = File(...)):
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
            file_size = save_file(
                file.file,
                file_path,
                max_size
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
            parsed = extract_text(str(file_path))

            if not isinstance(parsed, str) or not parsed.strip():
                raise ValueError("No text could be extracted.")

        except Exception:
            logger.exception("Document text extraction failed")
            raise HTTPException(
                status_code=422,
                detail="Could not extract text from the document."
            )

        # 8. Save contract information in MongoDB
        contract_data = {
            "filename": original_filename,
            "stored_filename": unique_name,
            "file_path": str(file_path),
            "size_bytes": file_size,
            "text_content": parsed,
            "status": "uploaded"
        }

        try:
            result = contracts_collection.insert_one(contract_data)

        except PyMongoError:
            logger.exception("MongoDB contract insertion failed")
            raise HTTPException(
                status_code=500,
                detail="Could not save contract information."
            )

        # 9. Return response
        return {
            "message": "Contract uploaded successfully",
            "contract_id": str(result.inserted_id),
            "filename": original_filename,
            "stored_filename": unique_name,
            "size_bytes": file_size,
            "extracted_text": parsed,
            "status": "uploaded"
        }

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


@router.get("/")
def list_contracts():
    """List all uploaded contracts from MongoDB."""

    try:
        contracts = []

        for doc in contracts_collection.find({}, {"text_content": 0}):
            doc["_id"] = str(doc["_id"])
            contracts.append(doc)

        return {"contracts": contracts}

    except PyMongoError:
        logger.exception("Failed to retrieve contracts")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contracts."
        )


@router.get("/{contract_id}")
def get_contract(contract_id: str):
    """Get a specific contract by ID."""

    # Validate MongoDB ObjectId
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid contract ID."
        )

    try:
        # Convert string ID into MongoDB ObjectId
        contract = contracts_collection.find_one(
            {"_id": ObjectId(contract_id)}
        )

        if contract is None:
            raise HTTPException(
                status_code=404,
                detail="Contract not found."
            )

        # Convert ObjectId into string for JSON response
        contract["_id"] = str(contract["_id"])

        return contract

    except PyMongoError:
        logger.exception("Failed to retrieve contract")

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve contract."
        )
