"""Thin HTTP routes for contract lifecycle operations."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile

from app.models import (
    ContractContentPublic,
    ContractListResponse,
    ContractPublic,
    ContractUploadResponse,
)
from app.ratelimit import limit_requests
from app.security import OwnerId, authenticated_owner
from app.service import contracts_service
from app.service.errors import (
    AnalysisConflictError,
    ContractNotFoundError,
    InvalidContractIdError,
    UploadContentMismatchError,
    UploadDuplicateConflictError,
    UploadStorageError,
    UploadTooLargeError,
    UploadUnprocessableError,
    UploadValidationError,
)


router = APIRouter(
    prefix="/contracts",
    tags=["contracts"],
    dependencies=[Depends(authenticated_owner), Depends(limit_requests)],
)


def _to_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (InvalidContractIdError, UploadValidationError)):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ContractNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (AnalysisConflictError, UploadDuplicateConflictError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, UploadTooLargeError):
        return HTTPException(status_code=413, detail=str(exc))
    if isinstance(exc, UploadContentMismatchError):
        return HTTPException(status_code=415, detail=str(exc))
    if isinstance(exc, UploadUnprocessableError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, UploadStorageError):
        return HTTPException(status_code=500, detail=str(exc))
    return HTTPException(status_code=500, detail="An unexpected error occurred.")


@router.post("/upload", response_model=ContractUploadResponse)
async def upload_contract(
    file: UploadFile = File(...),
    owner_id: OwnerId = None,
) -> ContractUploadResponse:
    """Upload a contract, extract text and save metadata in MongoDB."""

    try:
        return await contracts_service.upload_contract(
            filename=file.filename,
            file_obj=file.file,
            owner_id=owner_id,
        )
    except (
        UploadValidationError,
        UploadTooLargeError,
        UploadContentMismatchError,
        UploadUnprocessableError,
        UploadDuplicateConflictError,
        UploadStorageError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.get("/", response_model=ContractListResponse)
async def list_contracts(
    owner_id: OwnerId = None,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size")] = 20,
    offset: Annotated[int, Query(ge=0, description="Contracts to skip")] = 0,
) -> ContractListResponse:
    """List uploaded contracts, newest first, one page at a time."""

    try:
        return await contracts_service.list_contracts(
            owner_id=owner_id,
            limit=limit,
            offset=offset,
        )
    except UploadStorageError as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}/content", response_model=ContractContentPublic)
async def get_contract_content(
    contract_id: str,
    owner_id: OwnerId = None,
) -> ContractContentPublic:
    """Return extracted text and PDF page offsets for verbatim evidence highlighting."""

    try:
        return await contracts_service.get_contract_content(
            contract_id,
            owner_id=owner_id,
        )
    except (InvalidContractIdError, ContractNotFoundError, UploadStorageError) as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}", response_model=ContractPublic)
async def get_contract(
    contract_id: str,
    owner_id: OwnerId = None,
) -> ContractPublic:
    """Get a specific contract by ID, returning public fields only."""

    try:
        return await contracts_service.get_contract(
            contract_id,
            owner_id=owner_id,
        )
    except (InvalidContractIdError, ContractNotFoundError, UploadStorageError) as exc:
        raise _to_http_error(exc) from exc


@router.delete("/{contract_id}", status_code=204, response_class=Response)
async def delete_contract(
    contract_id: str,
    owner_id: OwnerId = None,
) -> Response:
    """Delete a contract, its saved analysis and any retained original file."""

    try:
        await contracts_service.delete_contract(
            contract_id,
            owner_id=owner_id,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        AnalysisConflictError,
        UploadStorageError,
    ) as exc:
        raise _to_http_error(exc) from exc
    return Response(status_code=204)
