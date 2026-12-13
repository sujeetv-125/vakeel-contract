import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query
from pymongo.errors import PyMongoError

from app.database import analysis_collection, contracts_collection
from app.service.gemini_analyze import (
    ContractAnalysisError,
    InvalidContractInput,
    analyze_contract,
)
from app.service.schemas import AnalysisType

router = APIRouter(
    prefix="/analysis",
    tags=["analysis"],
)

logger = logging.getLogger(__name__)


def _object_id(contract_id: str) -> ObjectId:
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(status_code=400, detail="Invalid contract ID.")
    return ObjectId(contract_id)


def _set_status(oid: ObjectId, status: str) -> None:
    """Best-effort status update (never raises, so it is safe inside error handlers)."""
    try:
        contracts_collection.update_one({"_id": oid}, {"$set": {"status": status}})
    except PyMongoError:
        logger.exception("Could not set contract status to %s", status)


@router.post("/analyze/{contract_id}")
async def analyze(
    contract_id: str,
    types: list[AnalysisType] | None = Query(
        default=None,
        description="Which analyses to run. Default: all four. Each one costs 1 free-tier request.",
    ),
    perspective: str | None = Query(
        default=None,
        max_length=120,
        description='Assess risk for this party, e.g. "the Client".',
    ),
):
    """Analyze an uploaded contract with Gemini and save the result."""

    oid = _object_id(contract_id)

    # 1. Load the contract
    try:
        contract = contracts_collection.find_one(
            {"_id": oid}, {"text_content": 1}
        )
    except PyMongoError:
        logger.exception("Failed to load contract")
        raise HTTPException(status_code=500, detail="Could not load contract.")

    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")

    text = contract.get("text_content")
    if not text:
        raise HTTPException(status_code=400, detail="Contract has no text content.")

    # 2. Claim it atomically so the same contract can't be analyzed twice at once
    #    (every run spends free-tier requests).
    claimed = contracts_collection.update_one(
        {"_id": oid, "status": {"$ne": "in_progress"}},
        {"$set": {"status": "in_progress"}},
    )
    if claimed.matched_count == 0:
        raise HTTPException(
            status_code=409, detail="This contract is already being analyzed."
        )

    # 3. Run Gemini (can take a while on the free tier: requests are paced)
    try:
        result = await analyze_contract(
            contract_id, text, types, perspective=perspective
        )
    except InvalidContractInput as exc:
        _set_status(oid, "failed")
        raise HTTPException(status_code=422, detail=str(exc))
    except ContractAnalysisError as exc:
        _set_status(oid, "failed")
        raise HTTPException(
            status_code=502,
            detail={"message": str(exc), "errors": exc.errors_by_analysis},
        )
    except BaseException:
        # Unexpected error, or the request was cancelled: never leave it stuck "in_progress".
        _set_status(oid, "failed")
        raise

    # 4. Save (one analysis per contract: re-running replaces the old one)
    document = result.model_dump(mode="json")
    try:
        analysis_collection.replace_one(
            {"contract_id": contract_id}, document, upsert=True
        )
    except PyMongoError:
        logger.exception("Failed to save analysis")
        _set_status(oid, "failed")
        raise HTTPException(
            status_code=500, detail="Analysis finished but could not be saved."
        )

    _set_status(oid, "processed")
    return document


@router.get("/{contract_id}")
def get_analysis(contract_id: str):
    """Return the saved analysis for a contract."""

    _object_id(contract_id)  # validates the id

    try:
        document = analysis_collection.find_one(
            {"contract_id": contract_id}, {"_id": 0}
        )
    except PyMongoError:
        logger.exception("Failed to load analysis")
        raise HTTPException(status_code=500, detail="Could not load analysis.")

    if document is None:
        raise HTTPException(status_code=404, detail="No analysis found for this contract.")

    return document