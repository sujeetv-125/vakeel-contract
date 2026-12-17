"""Routes exposing curated sample contracts for instant one-click evaluation."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app.config import SAMPLES_DIR
from app.models import (
    ContractUploadResponse,
    SampleContractPublic,
    SampleListResponse,
)
from app.ratelimit import limit_requests
from app.security import OwnerId
from app.service import contracts_service
from app.service.errors import (
    UploadContentMismatchError,
    UploadDuplicateConflictError,
    UploadStorageError,
    UploadTooLargeError,
    UploadUnprocessableError,
    UploadValidationError,
)


router = APIRouter(
    prefix="/samples",
    tags=["samples"],
    dependencies=[Depends(limit_requests)],
)


_SAMPLE_CATALOG: tuple[SampleContractPublic, ...] = (
    SampleContractPublic(
        id="indian-msa",
        title="Indian Master Services Agreement",
        jurisdiction="India (ICA 1872 & Arbitration Act 1996)",
        description=(
            "High-risk Bengaluru consulting MSA featuring unilateral termination, "
            "a Section 27 post-termination non-compete, a Section 12(5) sole arbitrator "
            "appointment, perpetual confidentiality, and no liability cap."
        ),
        filename="indian_msa.txt",
        recommended_perspective="the Vendor",
        highlights=[
            "Indian Contract Act s. 27",
            "Arbitration Act s. 12(5)",
            "Missing Liability Cap",
        ],
    ),
    SampleContractPublic(
        id="indian-employment",
        title="Indian Employment & Restraint Agreement",
        jurisdiction="India (ICA 1872 ss. 27, 28, 74)",
        description=(
            "Mumbai FinTech employment agreement containing a punitive bond penalty, "
            "an 18-month post-termination non-compete, and a 3-month claim bar."
        ),
        filename="indian_employment.txt",
        recommended_perspective="the Employee",
        highlights=[
            "Section 27 Non-Compete",
            "Section 28 Claim Bar",
            "Section 74 Penalty Bond",
        ],
    ),
    SampleContractPublic(
        id="mutual-nda",
        title="Delaware Mutual Non-Disclosure Agreement",
        jurisdiction="Delaware, USA",
        description=(
            "Balanced cross-border mutual NDA with capped liability, force majeure, "
            "mutual 30-day termination notice, and clean confidentiality terms."
        ),
        filename="mutual_nda.txt",
        recommended_perspective="the Receiving Party",
        highlights=[
            "Balanced Baseline",
            "Liability Cap Present",
            "Force Majeure Included",
        ],
    ),
)

_SAMPLES_BY_ID: dict[str, SampleContractPublic] = {
    item.id: item for item in _SAMPLE_CATALOG
}


def _sample_file_path(filename: str) -> Path:
    return Path(SAMPLES_DIR) / filename


@router.get("/", response_model=SampleListResponse)
async def list_samples() -> SampleListResponse:
    """List bundled sample contracts that exist on disk."""

    available = [
        sample
        for sample in _SAMPLE_CATALOG
        if _sample_file_path(sample.filename).is_file()
    ]
    return SampleListResponse(samples=available)


@router.post("/{sample_id}/import", response_model=ContractUploadResponse)
async def import_sample(
    sample_id: str,
    owner_id: OwnerId = None,
) -> ContractUploadResponse:
    """Import a bundled sample contract into the caller's workspace or tenant."""

    sample = _SAMPLES_BY_ID.get(sample_id)
    if sample is None:
        raise HTTPException(status_code=404, detail="Sample contract not found.")

    path = _sample_file_path(sample.filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Sample contract file is unavailable.")

    raw_bytes = path.read_bytes()
    try:
        return await contracts_service.upload_contract(
            filename=sample.filename,
            file_obj=io.BytesIO(raw_bytes),
            owner_id=owner_id,
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except UploadContentMismatchError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UploadUnprocessableError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except UploadDuplicateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UploadStorageError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
